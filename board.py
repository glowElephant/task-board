#!/usr/bin/env python3
"""board — Task Board(옛 이름 확인판). 여러 Claude 세션이 사용자에게 물을 것을 작업별 문서(탭 하나)로 모은다.

파일이 원본이다: $BOARD_DIR/<작업>/task.md (+ img/). 서버는 그 파일을 보여 주고 사용자의 답·메모·이미지를
그 자리에 고쳐 넣을 뿐 상태를 따로 갖지 않는다. 사용자가 [보내기]를 누르면 <작업>/.sent 가 바뀌고,
서버가 그 작업 세션에 채널(이 서버의 /mcp)로 바로 넣는다. 채널 없이 띄운 세션은 `board wait` 로 기다린다.

  board serve                               화면 서버 (127.0.0.1:BOARD_PORT) + 채널 MCP(/mcp)
                                            + 슬랙을 설정하면 밖에서 보는 문(127.0.0.1:BOARD_PUBLIC_PORT — Cloudflare 터널이 붙는다)
  board new <작업> --title T --session S    작업 문서 만들기 — 마지막 줄이 board wait 를 걸지 말지 알려 준다
  board wait <작업>... [--max 분]           (채널 없는 세션만) [보내기]까지 대기 — Bash run_in_background 로 건다
                                            exit 0 = 보냄(읽고 반영) · 3 = 시간 초과(다시 건다) · 5 = 이 세션은 채널이 있어 안 기다림
  board done <작업|번호>                    끝으로 표시 (목록 '끝난 작업' 으로) — 🔔 를 켠 작업이면 슬랙 DM 이 간다
  board list                                작업 목록
  board url [<작업|번호>]                   화면 주소 — 작업 이름 자리엔 번호(327·#327)도 된다(wait 도)
  board banner [--shot]                     이 세션의 '끝' 배너 꾸미기 — 설정 파일 경로·틀, --shot 이면 화면에 안 띄우고 PNG 로
  board remote add <이름> --out <파일>      다른 PC 세션의 문 — 토큰을 파일로(그 PC 의 board_remote.py 가 쓴다) · remote rm <이름>

설정: 환경변수 > ~/.config/board/env (KEY=VALUE). BOARD_DIR(기본 ~/board) · BOARD_PORT(기본 8770) ·
BOARD_EXTRA(옛 txt 문서 폴더, os.pathsep 로 여럿 — 탭으로 보여 주기만 한다) ·
SLACK_BOT_TOKEN + BOARD_SLACK_EMAIL 또는 BOARD_SLACK_USER(밖에서 볼 때 로그인 코드와 🔔 끝 알림을 그 사람 슬랙 DM 으로 — 둘 다 있어야 밖의 문이 열린다) ·
BOARD_PUBLIC_PORT(기본 BOARD_PORT+1) · BOARD_PUBLIC_URL(슬랙 알림 링크, 예 https://board.example.com) ·
BOARD_REMOTE_PORT(기본 BOARD_PORT+2 — 다른 PC 문, 127.0.0.1 에만 열고 그 PC 로는 SSH 역방향 터널) ·
BOARD_POPUP(0 이면 작업이 끝날 때 이 PC 화면 위 배너(popup.py)를 안 띄운다) ·
BOARD_PR_REPO(owner/repo — 'PR #N'·`say --pr N` 처럼 번호만 적은 PR 의 저장소, 없으면 번호만으론 안 묶는다).
"""
import argparse
import collections
import datetime
import fcntl
import hashlib
import hmac
import http.cookies
import http.server
import json
import mimetypes
import os
import pathlib
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

HOME = pathlib.Path.home()


def _config():
    cfg = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "board" / "env"
    vals = {}
    if cfg.is_file():
        for ln in cfg.read_text(encoding="utf-8").splitlines():
            k, sep, v = ln.partition("=")
            if sep and not k.strip().startswith("#"):
                vals[k.strip()] = v.strip().strip("'\"")   # 다른 .env 에서 옮겨 온 줄은 따옴표가 있다
    vals.update({k: v for k, v in os.environ.items() if k.startswith("BOARD_")})
    return vals


CFG = _config()
BOARD = pathlib.Path(CFG.get("BOARD_DIR") or HOME / "board").expanduser()
PORT = int(CFG.get("BOARD_PORT") or 8770)
EXTRA = [pathlib.Path(p).expanduser() for p in (CFG.get("BOARD_EXTRA") or "").split(os.pathsep) if p]
WEB = pathlib.Path(__file__).resolve().parent / "web"
SLACK_TOKEN = CFG.get("SLACK_BOT_TOKEN", "")   # 운영보드 슬랙 봇 토큰을 같이 쓴다(users:read.email · chat:write)
SLACK_EMAIL = CFG.get("BOARD_SLACK_EMAIL", "")  # 코드·알림을 받을 사람 — 회사 메일로 슬랙 계정을 찾는다(users:read.email)
SLACK_USER = CFG.get("BOARD_SLACK_USER", "")    # 또는 슬랙 멤버 ID(U…) — 봇에 메일 찾기 권한이 없을 때
PUBLIC_PORT = int(CFG.get("BOARD_PUBLIC_PORT") or PORT + 1)
PUBLIC_URL = CFG.get("BOARD_PUBLIC_URL", "").rstrip("/")
REMOTE_PORT = int(CFG.get("BOARD_REMOTE_PORT") or PORT + 2)
REMOTES = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "board" / "remotes.json"   # sha256(토큰) → {"name"}
LOGINS = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "board" / "logins.json"
USAGE = pathlib.Path(os.environ.get("XDG_CACHE_HOME") or HOME / ".cache") / "board" / "usage"   # 상태줄이 세션마다 남기는 한도 사용량
POPUP = (CFG.get("BOARD_POPUP") or "1") != "0"   # 화면(DISPLAY)은 띄울 때 gui_env() 가 본다
KEEP = 90 * 86400                              # 한 번 로그인하면 3달(11-12 사용자 "최대 3달동안")
_auth = {"code": "", "exp": 0.0, "tries": 0, "sent": [], "by_ip": {}, "wrong": []}   # 지금 코드(sha256)·만료·틀린 횟수·보낸 시각·IP별 보낸 시각·24시간 틀린 시각
DAY_WRONG = 20   # 밖의 문 24시간 틀린 코드 상한 — 없으면 1시간 50번 추측이 1년에 약 35%(12-08 #496 점검). 운영보드 DAILY_WRONG 과 같은 값
IMG_EXT = {"png", "jpg", "gif", "webp", "avif", "bmp", "mp4", "webm", "mov"}   # 화면에 붙일 수 있는 것 — html·svg 를 올려 같은 출처에서 돌리지 못하게
ISOLATE = {"text/html", "image/svg+xml", "application/xhtml+xml", "text/xml", "application/xml"}   # /files 에서 스크립트가 돌 수 있는 것 — 따로 된 출처(sandbox)로
_auth_lock = threading.Lock()
_fails = {}                                    # 밖의 IP → (틀린 횟수, 막힌 끝 시각) — 5번 틀리면 10분
_LOOK = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Task Board</title><style>*{box-sizing:border-box}body{font:16px system-ui,sans-serif;background:#f4f5f7;color:#222;display:grid;place-items:center;min-height:100vh;margin:0}
main{background:#fff;padding:28px;border-radius:10px;box-shadow:0 2px 12px #0002;display:grid;gap:12px;width:min(320px,88vw)}
form{display:grid;gap:12px}input,button{font:inherit;padding:11px;border-radius:6px;border:1px solid #ccc}
input{font-size:22px;letter-spacing:.3em;text-align:center;width:100%;min-width:0}button{background:#d9480f;color:#fff;border:0;font-weight:600}
button.link{background:none;color:#1d5fd1;padding:0;font-weight:400}span{color:#555;font-size:14px}p{margin:0;color:#c33;font-size:14px}
@media (prefers-color-scheme:dark){body{background:#13161b;color:#e5e8ee}main{background:#1b1f26}span{color:#98a2b3}input{background:#13161b;color:#e5e8ee;border-color:#2d333d}}</style>
<main><b>Task Board</b>"""
LOGIN = _LOOK + """<span>슬랙 DM 으로 6자리 코드를 보냅니다.</span><p><!--e--></p>
<form method="post" action="/login/code"><button>슬랙으로 코드 받기</button></form></main>"""
CODE = _LOOK + """<span>슬랙 DM 으로 온 6자리 코드 — 5분 안에 넣어 주세요.</span>
<form method="post" action="/login"><input name="code" size="6" inputmode="numeric" autocomplete="one-time-code" maxlength="6" autofocus>
<p><!--e--></p><button>열기</button></form><form method="post" action="/login/code"><button class="link">코드 다시 받기</button></form></main>"""

FM = re.compile(r"\A---\n(.*?)\n---\n?", re.S)
ITEM = re.compile(r"^###\s*\[([ ~vV])\]\s*([^\s.]+)\.?\s*(.*)$")
HEAD = re.compile(r"^#{1,3}\s")
DONE = {"끝", "done"}
MEMO = "메모"


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


# ── 문서 해석 ────────────────────────────────────────────────────────────────

def fences(lines):
    """줄마다 코드 펜스 안인지 — 펜스 안의 `# 주석`·`->` 를 제목·답으로 읽지 않으려고."""
    inside, out = False, []
    for ln in lines:
        if ln.lstrip().startswith("```"):
            out.append(True)
            inside = not inside
        else:
            out.append(inside)
    return out


def split(text):
    m = FM.match(text)
    meta = {}
    if m:
        for ln in m.group(1).splitlines():
            k, sep, v = ln.partition(":")
            if sep:
                meta[k.strip()] = v.strip()
    return meta, (text[m.end():] if m else text)


def scan(lines):
    """질문 하나의 줄 → (설명 줄, 대화). `->` 는 사용자, `⇒` 는 세션. 붙어 있는 다음 줄은 같은 말."""
    desc, ents = [], []
    for i, (ln, fenced) in enumerate(zip(lines, fences(lines))):
        s = ln.strip()
        who = None if fenced else "me" if s.startswith("->") else "claude" if s.startswith("⇒") else None
        last = ents[-1] if ents else None
        glued = last is not None and last["b"] == i
        if who:
            t = s[2:] if who == "me" else s[1:]
            t = t[1:] if t[:1] == " " else t
            if glued and last["who"] == who:
                last["text"] += "\n" + t
                last["b"] = i + 1
            else:
                ents.append({"who": who, "text": t, "a": i, "b": i + 1})
        elif glued and s:
            last["text"] += "\n" + s
            last["b"] = i + 1
        else:
            desc.append(ln)
    return desc, ents


NOW = re.compile(r"^[-*\s]*(?:\*\*)?지금(?:\*\*)?\s*[:：]\s*(.+)$", re.M)


def brief(body):
    """`## 요약` 본문."""
    m = re.search(r"^##\s*요약[ \t]*\n(.*?)(?=^#{1,3}\s|\Z)", body, re.M | re.S)
    return m.group(1).strip() if m else ""


def doing(br):
    """지금 하는 일 한 줄 — 요약의 `지금: …` 줄, 없으면 요약 첫 줄(11-11 사용자 "뭐가 진행중인지 알기가 힘들거든")."""
    m = NOW.search(br)
    line = m.group(1) if m else next((l for l in br.split("\n") if l.strip()), "")
    return re.sub(r"\*\*|`", "", line).strip(" -*")[:140]


WHEN = re.compile(r"(?:(\d{1,2})[-/](\d{1,2})\D{0,8}?)?(?:(새벽|아침|오전|오후|저녁|밤)\s*)?(\d{1,2})(?::(\d{2})|시(?!간)(?:\s*(\d{1,2})분)?)")


def until(line, base, now=None):
    """`지금:` 줄의 시각 중 아직 안 온 가장 이른 것(epoch) — 예약·예정을 기다리는 작업(11-17 사용자 "예약이거든?").
    날짜 없는 시각은 문서를 고친 뒤 처음 오는 그 시각. 시각이 다 지났으면 None → 다시 '멈춤' 판정을 받는다.
    ponytail: 시각이 있으면 다 기다림으로 본다 — 그 시각에 세션이 할 일인지는 모른다."""
    now, b, out = now or time.time(), datetime.datetime.fromtimestamp(base), []
    for mo, dd, ap, hh, mi, mi2 in WHEN.findall(line or ""):
        h, m = int(hh) + (12 if ap in ("오후", "저녁", "밤") and int(hh) < 12 else 0), int(mi or mi2 or 0)
        try:
            if mo:
                t = datetime.datetime(b.year, int(mo), int(dd), h, m)
                if t < b - datetime.timedelta(days=180):   # 12월에 쓴 "01-02" 는 다음 해
                    t = t.replace(year=b.year + 1)
            else:
                t = b.replace(hour=h, minute=m, second=0, microsecond=0)
                if t <= b - datetime.timedelta(hours=3):   # 밤 23시에 쓴 "07:00" = 내일 아침
                    t += datetime.timedelta(days=1)
                elif t <= b:   # 조금 전 시각은 이미 한 일(예: "켜짐(09:35)") — 내일 예약으로 읽어 '예약 12-09 09:35'가 떴다(12-08 #483)
                    continue
        except ValueError:   # 24:00·13월 같은 것
            continue
        if t.timestamp() > now:
            out.append(t.timestamp())
    return min(out, default=None)


_live = {"at": 0.0, "v": {}}


def live():
    """sid → 'busy'·'idle' — Claude Code 가 sessions/<pid>.json 에 적는 status(살아 있는 pid 만). 3초 캐시.
    세션 단위다 — 일하는 중이어도 이 작업이 아닐 수 있다."""
    if time.time() - _live["at"] > 3:
        v = {}
        for f in pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or HOME / ".claude").glob("sessions/*.json"):
            try:
                st = json.loads(f.read_text(encoding="utf-8"))
                if pathlib.Path(f"/proc/{st['pid']}").exists():
                    v[st["sessionId"]] = "idle" if st.get("status") == "idle" else "busy"
            except (OSError, ValueError, KeyError, TypeError):
                pass
        _live.update(at=time.time(), v=v)
    return _live["v"]


def unacked(es):
    """끝에 붙은 세션 '받음 — …'(중간 답)을 뗀 말들 — 그 앞 사용자 말(고른 단추)은 아직 반영 전이다.
    12-09 #519: Q25 에 A 를 누르자 세션이 미리 알림에 '받음 — 정식 배달 받는 대로 올림' 을 달았고, 마지막 말이 세션이라 다시 '내 차례'·단추가 떴다."""
    i = len(es)
    while i and es[i - 1]["who"] == "claude" and es[i - 1]["text"].lstrip().startswith("받음"):
        i -= 1
    return es[:i]


def turn(status, ents):
    if status == "v":
        return "done"
    es = unacked(ents)
    return "claude" if es and es[-1]["who"] == "me" else "me"


# 글자 뒤 모양: `A 이름` · `A: 이름` · `A) 이름` · `A. 이름` · `A(추천): 이름` — 세션마다 쓰는 모양이 달라 모양을 맞추라는 지시로는 안 지켜졌다
# (12-08 #487 맥 세션 `- A(추천): …` 에 단추가 안 생김). 그래서 지시 대신 흔한 모양을 다 읽는다
OPT = re.compile(r"(?:^|(?<=\s))(?:[-*]\s+)?(\*\*)?([A-H])(?:\*\*)?(?:\s*[:：)]\s*|\.\s+|\s+|(?=[(（]))(?=\S)")
OPT_REC = re.compile(r"[(（]\s*(?:추천|권장)[^)）]*[)）]\s*[:：.]?\s*")


def split_dot(ln):
    """' · ' 로 나누되 괄호 안은 안 나눈다 — 'A 고침(… '연락 없음 · N시간 전 값'…) · B 그대로' 가 셋으로 쪼개져 설명이 잘렸다(12-07 #477)."""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(ln):
        depth += ch in "(（[" and 1 or ch in ")）]" and -1 or 0
        if depth <= 0 and ln.startswith(" · ", i) and (i == 0 or ln[i - 1] != " "):
            out.append(ln[start:i]); start = i + 3
    return out + [ln[start:]]


def choices(desc):
    """질문 설명의 선택지 → 화면의 객관식 단추(11-17 사용자 "객관식으로 선택할 수 있게"). 세션이 이미 쓰는 두 모양을 읽는다:
    한 줄 `A 이름(추천) · B 이름 · C 이름`(첫 칸은 앞에 말이 있어도 됨), 또는 줄마다 `A 이름` / `**A 이름**`.
    A 부터 차례로 둘 이상일 때만. 이름 = 굵은 글씨, 없으면 첫 `(`·`:`·`—`·`. ` 앞."""
    segs = []
    for n, ln in enumerate(desc.split("\n")):
        parts = split_dot(re.sub(r"^\s*·\s*", "", ln))   # 줄 머리 `· B …`(앞 줄에 이어 쓴 선택지)도
        for i, part in enumerate(parts):
            m = (OPT.search if i == 0 and len(parts) > 1 else OPT.match)(part)
            if m and (m.start() == 0 or len(parts) > 1):
                segs.append((m.group(2), bool(m.group(1)), part[m.end():], n, part[:m.start()].strip() if i == 0 else ""))
    out = []
    for key, bold_open, rest, n, lead in segs:
        if r := OPT_REC.match(rest):   # `A(추천): 이름` — 추천 표시를 떼고 이름부터
            rest = rest[r.end():] + " (추천)" if r.end() < len(rest) else rest
        rest = re.sub(r"^(?:—|–|-|:|：)\s+", "", rest)   # `A — 이름`·`A(추천) — 이름`
        if key == "A":
            if len(out) >= 2:
                break
            out = []
        elif not out or ord(key) != ord(out[-1]["key"]) + 1:
            continue
        b = re.match(r"\*\*(.+?)\*\*", rest) or (bold_open and re.match(r"(.+?)\*\*", rest))
        name = b.group(1) if b else re.split(r"\s*[(（:：]|\s+—|\.\s", rest, maxsplit=1)[0]
        name = re.sub(r"\*\*|`", "", name).strip()
        text = re.sub(r"\*\*|`", "", rest).strip()
        more = text[len(name):].strip() if text.startswith(name) else text   # 카드 아랫줄 — 이름 뒤 설명, '(추천 — 이유)' 는 '이유'만(추천은 배지)
        more = re.sub(r"^\((.*)\)$", r"\1", more).strip()
        more = re.sub(r"^추천\s*(?:[—\-:,·.]\s*)?", "", more).strip(" —-:·.")
        out.append({"key": key, "label": name[:28] + ("…" if len(name) > 28 else ""), "rec": "추천" in rest,
                    "text": text, "more": more, "ln": n, "lead": lead})
    return out if len(out) >= 2 else []


def desc_ui(desc, cs):
    """화면용 설명 — 선택지 줄(카드로 그린다)과 ✎ 줄(입력 칸으로 그린다)은 뺀다. 선택지 앞에 붙은 말('어느 쪽? A … · B …')은 남긴다."""
    lead = {c["ln"]: c["lead"] for c in cs if c["key"] == "A"}
    used = {c["ln"] for c in cs}
    out = [lead.get(n, "") if n in used else ln for n, ln in enumerate(desc.split("\n"))]
    return FIELD.sub("", "\n".join(l for n, l in enumerate(out) if n not in used or l)).strip()


# A2UI(Google, 12-07 #478)식 질문 부품 — 세션은 정해진 몇 가지 모양만 쓰고 화면이 그 모양을 단추·칸으로 그린다(글 대신 누르기).
# 단추 하나 = 바로 보냄(A2UI Button 의 action), 여러 개 고르기·입력 칸 = 화면에만 두었다가 [보내기]로 한 번에(A2UI 의 입력 부품 → 다음 action 에 실림).
MULTI = re.compile(r"\(여러\s*개\)")
FIELD = re.compile(r"^\s*✎\s*([^:：\n]+?)\s*[:：][ \t]*(.*)$", re.M)


def fields(desc):
    """`✎ 이름: 기본값` 줄 → 입력 칸(기본값이 미리 들어가 있어 맞으면 [보내기]만)."""
    return [{"label": m.group(1).strip()[:40], "value": m.group(2).strip()} for m in FIELD.finditer(desc)]


A2UI_BLOCK = re.compile(r"^```a2ui[ \t]*\n(.*?)^```", re.S | re.M)
A2UI_PARTS = {"Text", "Image", "Icon", "Row", "Column", "List", "Card", "Tabs", "Modal", "Divider", "Button", "TextField", "CheckBox",
              "ChoicePicker", "Slider", "DateTimeInput", "Event", "openUrl", "surface"}


def a2ui_check(text):
    """세션이 짠 화면(```a2ui) 가벼운 검사 — 화면이 못 그리는 것(모르는 부품·root 없음·괄호·따옴표)을 say 가 그 자리에서 알린다.
    A2UI 가 부품 목록(스키마)으로 에이전트 출력을 거르는 것과 같은 자리. 자세한 문법 오류는 화면이 줄 번호와 함께 보여 준다."""
    out = []
    for m in A2UI_BLOCK.finditer(text):
        src = re.sub(r'r?"""[\s\S]*?"""|r?"(?:\\.|[^"\\\n])*"', '""', m.group(1))
        if src.count('"') % 2:
            out.append("따옴표가 안 닫힘")
        src = re.sub(r'"[^"]*"', '""', src)
        bad = sorted({n for n in re.findall(r"\b([A-Za-z_]\w*)\s*\(", src) if n not in A2UI_PARTS})
        if bad:
            out.append("모르는 부품 " + "·".join(bad))
        if not re.search(r"(?m)^\s*root\s*=", src):
            out.append("root = … 가 없음")
        for a, b in ("()", "[]", "{}"):
            if src.count(a) != src.count(b):
                out.append(f"'{a}' '{b}' 짝이 안 맞음")
    return out


UI_DONE = "⇒ (화면 바꿈)"


def ui_replace(text, item_id, src):
    """그 질문(메모) 안 마지막 ```a2ui 블록을 새 화면으로 — A2UI updateComponents. 단추 누름에 세션이 글을 쌓지 않고
    같은 자리 화면을 바꿔 답한다(12-08 #478 사용자 "인터랙션한듯한 ui … 지금은 전혀 안느껴지긴해")."""
    lines = text.split("\n")
    fz = fences(lines)
    if item_id == MEMO:
        start = next(i for i, l in enumerate(lines) if not fz[i] and HEAD.match(l) and l.lstrip("#").strip() == MEMO)
        end = next((j for j in range(start + 1, len(lines)) if not fz[j] and HEAD.match(lines[j])), len(lines))
    else:
        start, end = _item_range(lines, item_id)
    opens = [i for i in range(start, end) if lines[i].strip().startswith("```a2ui")]
    if not opens:
        raise ValueError(f"{item_id} 에 a2ui 화면이 없음 — 처음 화면은 --ask·--answer·--memo 글에 ```a2ui 로 넣는다")
    i = opens[-1]
    j = next(k for k in range(i + 1, end) if lines[k].strip().startswith("```"))
    m = re.match(r"^\s*```a2ui[ \t]*\n(.*?)\n?```\s*$", src, re.S)
    lines[i + 1:j] = (m.group(1) if m else src.strip("\n")).split("\n")
    return "\n".join(lines)


def shape(b):
    """질문이 화면에 어떻게 그려지나 — say --ask 가 세션에게 바로 알려 준다(모양을 틀리면 단추가 안 생겨 사용자가 글로 답해야 한다)."""
    cs, fs, out = b.get("choices") or [], b.get("fields") or [], []
    if cs:
        rec = next((c["key"] for c in cs if c["rec"]), "")
        out.append(("여러 개 고르기 " if b.get("multi") else "단추 ") + "·".join(c["key"] for c in cs) + (f" 추천 {rec}" if rec else " — 추천 표시 없음"))
    if fs:
        out.append(f"입력 칸 {len(fs)}개")
    if A2UI_BLOCK.search(b.get("desc", "")):
        out.append("화면(a2ui)")
    return ", ".join(out)


def parse(body):
    """본문 → 블록 목록: md / item(### [ ] Q1. 제목 ~ 다음 제목) / memo(## 메모 아래)."""
    lines = body.split("\n")
    out, cur = [], None
    for ln, fenced in zip(lines, fences(lines)):
        m = None if fenced else ITEM.match(ln)
        if m:
            cur = {"type": "item", "status": m.group(1).lower(), "id": m.group(2), "title": m.group(3), "lines": []}
            out.append(cur)
            continue
        if not fenced and HEAD.match(ln):
            cur = None
            if ln.lstrip("#").strip() == MEMO:
                out.append({"type": "md", "lines": [ln]})
                cur = {"type": "memo", "lines": []}
                out.append(cur)
                continue
        if cur is None:
            if not out or out[-1]["type"] != "md":
                out.append({"type": "md", "lines": []})
            out[-1]["lines"].append(ln)
        else:
            cur["lines"].append(ln)
    for b in out:
        lines = b.pop("lines")
        if b["type"] == "item":
            desc, ents = scan(lines)
            b["desc"] = "\n".join(desc).strip()
            b["entries"] = [{"who": e["who"], "text": e["text"]} for e in ents]
            b["turn"] = turn(b["status"], ents)
            b["choices"] = choices(b["desc"])
            b["multi"] = bool(b["choices"]) and bool(MULTI.search(b["title"] + "\n" + b["desc"]))
            b["fields"] = fields(b["desc"])
            b["desc_ui"] = desc_ui(b["desc"], b["choices"])
        elif b["type"] == "memo":
            desc, ents = scan(lines)
            b["desc"] = "\n".join(desc).strip()
            b["entries"] = [{"who": e["who"], "text": e["text"]} for e in ents]
        else:
            b["text"] = "\n".join(lines).strip("\n")
    return out


def _item_range(lines, item_id):
    fz = fences(lines)
    start = next(i for i, l in enumerate(lines) if not fz[i] and (m := ITEM.match(l)) and m.group(2) == item_id)
    end = next((i for i in range(start + 1, len(lines)) if not fz[i] and HEAD.match(lines[i])), len(lines))
    return start, end


def qid_next(ids):
    """다음 빈 질문 번호 — Q 숫자 중 가장 큰 것 + 1."""
    return "Q%d" % (max([int(x[1:]) for x in ids if x[:1] == "Q" and x[1:].isdigit()] + [0]) + 1)


def fix_dup_ids(text):
    """같은 번호 질문이 둘이면 뒤엣것을 다음 빈 번호로 — 화면 답·`_item_range` 는 번호로 첫 질문만 찾는다(12-07 routine-watch Q2 두 개)."""
    lines = text.split("\n")
    fz, seen, dups = fences(lines), set(), []
    for i, ln in enumerate(lines):
        if not fz[i] and (m := ITEM.match(ln)):
            dups.append(i) if m.group(2) in seen else seen.add(m.group(2))
    for i in dups:
        q = qid_next(seen)
        seen.add(q)
        m = ITEM.match(lines[i])
        lines[i] = lines[i][:m.start(2)] + q + lines[i][m.end(2):]
    return "\n".join(lines), len(dups)


def add_answer(text, item_id, answer):
    """사용자 말을 질문(item_id) 또는 ## 메모(MEMO) 끝에 덧붙인다 — 화면은 보낸 칸을 비우고 대화에 쌓는다."""
    if not answer.strip():
        return text
    # 앞 빈 줄 = 말 나눔 — 연달아 보낸 말이 한 말풍선·첫 시각으로 붙었다(12-08 #483). 배달은 끝에 이어진 사용자 말을 다 싣는다(tail_me)
    return append_lines(text, item_id, [""] + [("-> " + l) if l else "->" for l in answer.rstrip().split("\n")])


def tail_me(b):
    """끝에 이어진 사용자 말 전부(한 줄씩 나뉘어 있어도) — 세션이 아직 답하지 않은 말."""
    es = unacked(b.get("entries") or [])
    i = len(es)
    while i and es[i - 1]["who"] == "me":
        i -= 1
    return "\n".join(e["text"] for e in es[i:])


def append_lines(text, item_id, new):
    """줄들을 질문(item_id) 또는 ## 메모 끝(꼬리 빈 줄 앞)에 넣는다 — 메모 칸이 없으면 만든다."""
    lines = text.split("\n")
    fz = fences(lines)
    if item_id == MEMO:
        start = next((i for i, l in enumerate(lines) if not fz[i] and HEAD.match(l) and l.lstrip("#").strip() == MEMO), None)
        if start is None:
            while lines and not lines[-1].strip():
                lines.pop()
            return "\n".join(lines + ["", "## " + MEMO] + new[new[:1] == [""]:] + [""])
        end = next((j for j in range(start + 1, len(lines)) if not fz[j] and HEAD.match(lines[j])), len(lines))
    else:
        start, end = _item_range(lines, item_id)
    k = end
    while k > start + 1 and not lines[k - 1].strip():
        k -= 1
    lines[k:k] = new[k == start + 1 and new[:1] == [""]:]   # 칸 머리 바로 밑이면 나눔 빈 줄은 필요 없다
    return "\n".join(lines)


def set_meta(text, key, value):
    m = FM.match(text)
    if not m:
        return f"---\n{key}: {value}\n---\n" + text
    rows = [l for l in m.group(1).splitlines() if l.partition(":")[0].strip() != key] + [f"{key}: {value}"]
    return "---\n" + "\n".join(rows) + "\n---\n" + text[m.end():]


# ── 파일 ─────────────────────────────────────────────────────────────────────

def write(path, text):
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def resolve(tid):
    """작업 id → (문서 파일, 작업 폴더). 옛 txt 는 'txt:<파일명>', 폴더 없음."""
    if tid.startswith("txt:"):
        name = tid[4:]
        if name and "/" not in name and not name.startswith("."):
            for d in EXTRA:
                f = d / name
                if f.suffix == ".txt" and f.is_file():
                    return f, None
        raise KeyError(tid)
    if not tid or "/" in tid or tid.startswith("."):
        raise KeyError(tid)
    d = BOARD / tid
    if not (d / "task.md").is_file():
        raise KeyError(tid)
    return d / "task.md", d


_heard = {"at": 0.0, "ids": set()}


def listeners():
    """지금 `board wait` 가 듣고 있는 작업 — /proc 명령줄에서 읽는다(세션의 옛 코드 wait 도 잡힌다). 2초 캐시.
    Claude Code 는 메모리가 모자라면 쉬는 세션의 백그라운드 셸을 정리한다 — 그러면 [보내기]가 아무도 못 깨운다(11-04 실측 4개 세션)."""
    if time.time() - _heard["at"] < 2:
        return _heard["ids"]
    ids = set()
    for c in pathlib.Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = [x.decode(errors="replace") for x in c.read_bytes().split(b"\0") if x]
        except OSError:
            continue
        if "wait" not in args or not any(pathlib.Path(x).name in ("board", "board.py") for x in args[:args.index("wait")]):
            continue
        rest, i = args[args.index("wait") + 1:], 0
        while i < len(rest):
            if rest[i].startswith("--"):
                i += 1 if "=" in rest[i] else 2   # --max 110 / --max=110
                continue
            try:
                ids.add(tid_of(rest[i]))   # board wait 327 처럼 번호로 건 것도
            except KeyError:
                ids.add(rest[i])
            i += 1
    _heard.update(at=time.time(), ids=ids)
    return ids


def unread(d):
    sent, seen = d / ".sent", d / ".seen"
    return sent.exists() and (not seen.exists() or sent.stat().st_mtime_ns > seen.stat().st_mtime_ns)


def summary(tid):
    f, d = resolve(tid)
    text = f.read_text(encoding="utf-8", errors="replace")
    if d is None:
        mine = len(re.findall(r"^\s*→ 사용자[^:\n]*:\s*$", text, re.M))
        recent = time.time() - f.stat().st_mtime < 2 * 86400   # 옛 txt 는 끝 표시가 없다 — 이틀 손 안 대면 끝으로 본다
        return {"id": tid, "kind": "txt", "title": text.split("\n", 1)[0].strip()[:80] or f.name,
                "session": "txt 문서 · " + str(f.parent).replace(str(HOME), "~"),
                "status": "진행 중" if mine or re.search(r"^\s*\[[ ~]\]", text, re.M) or recent else "끝",
                "mine": mine, "waiting": 0, "mtime": f.stat().st_mtime,
                "asks": [m.group(1).strip() for m in re.finditer(r"^\s*\[ \]\s*(.+)$", text, re.M)]}
    meta, body = split(text)
    blocks = parse(body)
    items = [b for b in blocks if b["type"] == "item"]
    status = "끝" if meta.get("status", "") in DONE else "진행 중"
    mine, waiting, now = sum(i["turn"] == "me" for i in items), sum(i["turn"] == "claude" for i in items), doing(brief(body))
    # 멈춤: 진행 중인데 세션은 일 안 하고(쉼·꺼짐) 사용자에게 열린 질문도 없다 — 세션이 규칙을 지켰는지와 상관없이 사실로 판정한다.
    # 11-12 Steam: 사용자 할 일("5분 실행")이 닫은 질문 답에만 있어 '내 차례 없음'으로 떴다. 남이 할 일만 기다리면 `지금: … 기다림`(기존 규칙).
    sched = until(now, f.stat().st_mtime) if status == "진행 중" else None
    stuck = status == "진행 중" and not mine and not waiting and live().get(meta.get("sid", "")) != "busy" and "기다림" not in (now or "") and not sched
    hits, new = chan_targets(meta), unread(d)
    with _chans_lock:
        held = new and bool(hits) and all(chan_busy(_chans[m]) for m in hits if m in _chans)   # 보냈는데 세션이 일하는 중 — 끝나면 들어간다
    return {"id": tid, "no": no_of(tid), "kind": "task", "title": meta.get("title") or tid, "session": meta.get("session", ""), "sid": meta.get("sid", ""),
            "status": status, "stuck": stuck, "until": sched,
            # 12-07 #476 Q2=B: 사흘 넘게 아무도 손 안 댄 열린 작업은 화면에 '멈춤'만(세션에 묻지는 않는다)
            "idle": int((time.time() - f.stat().st_mtime) // 86400) if status == "진행 중" and not sched and time.time() - f.stat().st_mtime > 3 * 86400 else 0,
            "mine": mine or int(stuck), "waiting": waiting,
            "late": sum(bool(i["entries"]) and i["entries"][-1]["who"] == "me" for i in items),   # 세션이 '받음' 도 안 단 사용자 말 — 무응답 리포트용
            "asks": [f"{i['id']}. {i['title']}" for i in items if i["turn"] == "me"],
            "listening": tid in listeners() or bool(hits), "unread": new, "held": held, "mtime": f.stat().st_mtime,
            "now": now, "brief": brief(body)[:600], "live": live().get(meta.get("sid", "")),
            "bell": (d / ".bell").exists(), "local": is_local(meta), "news": news(d, meta, body, blocks, f.stat().st_mtime), "prs": pr_view(d)}


def all_ids():
    ids = [p.name for p in sorted(BOARD.iterdir()) if (p / "task.md").is_file()] if BOARD.is_dir() else []
    seen = set()
    for d in EXTRA:
        for f in sorted(d.glob("*.txt")) if d.is_dir() else []:
            if f.name not in seen:
                seen.add(f.name)
                ids.append("txt:" + f.name)
    return ids


# ── 작업 번호 ────────────────────────────────────────────────────────────────
# 11-25 사용자 "세션에서 관리하는 테스크번호로 테스크를 내가 확인해서 세션한테 말할때 편하도록" — Q1=A: 보드 전체에 하나, 만든 순, 다시 안 씀.
# 문서 머리가 아니라 `.numbers.json` 한 곳에 둔다 — 세션 Write·맥 put 이 머리를 다시 써도 번호가 안 사라지고,
# 처음 매길 때 문서 325개의 수정 시각(목록 순서·'갱신' 시각·읽음 표시)을 건드리지 않는다.
_nums = {"at": 0.0, "ids": {}, "board": None}


def born(tids):
    """폴더가 생긴 시각 — 파이썬 3.10 엔 st_birthtime 이 없어 GNU stat %.9W(초 단위면 같은 초에 만든 것끼리 이름순이 된다). 모르면(0·실패) task.md 수정 시각."""
    w = subprocess.run(["stat", "-c", "%.9W", *(str(BOARD / t) for t in tids)], capture_output=True, text=True).stdout.split()
    out = {}
    for i, t in enumerate(tids):
        f = BOARD / t / "task.md"
        try:
            b = float(w[i]) if len(w) == len(tids) else 0.0
        except ValueError:
            b = 0.0
        out[t] = b or (f.stat().st_mtime if f.exists() else time.time())
    return out


def numbers():
    """작업 id → 번호. 번호 없는 작업은 폴더가 생긴 순으로 다음 번호를 받는다. 지운 작업의 번호는 다시 안 쓴다(next 만 오른다).
    서버(목록 2초마다)와 CLI(board new)가 같이 부른다 — 파일 잠금 안에서 읽고 쓴다. 1초 캐시."""
    if not BOARD.is_dir():
        return {}
    if time.time() - _nums["at"] < 1 and _nums["board"] == BOARD:
        return _nums["ids"]
    nums = BOARD / ".numbers.json"
    with open(BOARD / ".numbers.lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            v = json.loads(nums.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            v = {"next": 1, "ids": {}}
        new = [t for t in all_ids() if not t.startswith("txt:") and t not in v["ids"]]
        if new:
            b = born(new)
            for t in sorted(new, key=lambda t: (b[t], t)):
                v["ids"][t] = v["next"]
                v["next"] += 1
            write(nums, json.dumps(v, ensure_ascii=False))
    _nums.update(at=time.time(), ids=v["ids"], board=BOARD)
    return v["ids"]


def no_of(tid):
    if tid.startswith("txt:"):
        return None
    n = numbers().get(tid)
    if n is None:   # 1초 캐시 사이에 막 생긴 작업
        _nums["at"] = 0
        n = numbers().get(tid)
    return n


def tid_of(x):
    """작업 이름 또는 번호(327·#327) → 작업 이름. 숫자만인 폴더(예: 1502)가 있으면 그 폴더가 먼저 — 번호로 부르려면 #1502."""
    if x.startswith("#") or (x.isdigit() and not (BOARD / x / "task.md").is_file()):
        hit = next((t for t, n in numbers().items() if str(n) == x.lstrip("#")), None)
        if hit is None:
            raise KeyError(x)
        return hit
    return x


def search(q, hide=lambda tid: False):
    """문서 전체(제목·요약·질문·답·메모)에서 찾기 — 끝난 작업까지(11-12 사용자 "검색기능 … 끝난작업까지 포함해서").
    빈칸으로 나눈 낱말이 모두 들어 있는 작업만, 대소문자 무시. 본문에서 처음 걸린 줄을 미리보기로 준다. 최근 고친 순."""
    terms = [t.lower() for t in q.split()][:8]
    out = []
    for tid in all_ids() if terms else []:
        try:
            f, _ = resolve(tid)
            text = f.read_text(encoding="utf-8", errors="replace")
            if not all(t in text.lower() for t in terms) or hide(tid):
                continue
        except (KeyError, OSError):
            continue
        body = text if tid.startswith("txt:") else split(text)[1]
        line = next((ln for ln in body.splitlines() if any(t in ln.lower() for t in terms)), "")
        line = re.sub(r"^\s*(?:-> |⇒ |#+\s*(?:\[[ ~v]\]\s*)?|[-*]\s+)", "", line).strip()
        i = min((line.lower().find(t) for t in terms if t in line.lower()), default=0)
        snip = line[max(0, i - 40):i + 100]
        out.append({"id": tid, "snippet": ("…" if i > 40 else "") + snip + ("…" if i + 100 < len(line) else ""), "mtime": f.stat().st_mtime})
    out.sort(key=lambda x: -x["mtime"])
    try:   # 번호(327·#327)면 그 작업을 맨 위에 — 화면은 Enter 로 맨 위를 연다
        t = tid_of("#" + q.strip().lstrip("#")) if re.fullmatch(r"#?\d+", q.strip()) else None
    except KeyError:
        t = None
    if t and not hide(t) and (BOARD / t / "task.md").is_file():
        out = [{"id": t, "snippet": f"작업 번호 #{no_of(t)}", "mtime": (BOARD / t / "task.md").stat().st_mtime}] + [x for x in out if x["id"] != t]
    return out


def detail(tid):
    f, d = resolve(tid)
    text = f.read_text(encoding="utf-8", errors="replace")
    out = summary(tid) | {"raw": text}
    if d is not None:
        meta, body = split(text)
        out["blocks"] = parse(body)
        stamp(d, out["blocks"], f.stat().st_mtime)
        news(d, meta, body, out["blocks"], f.stat().st_mtime)
        # 문서가 부르는 그림의 수정 시각 — 화면이 주소에 ?v= 로 붙여, 같은 그림은 다시 받지 않고 바뀐 그림만 새로 받는다
        out["files"] = {s: (p.stat().st_mtime_ns) for s in set(re.findall(r"!\[[^\]]*\]\(([^)\s]+)", text))
                        if (p := (d / s).resolve()).is_file() and d.resolve() in p.parents}
    return out


def stamp(d, blocks, mtime, first=False):
    """말마다 받은 시각을 entries 에 `at` 으로 단다(11-11 사용자 "언제 받은건지 알수가 없어").
    문서엔 시각이 없다(세션은 Edit 로 `⇒` 를 쓴다) — 서버가 문서가 바뀔 때마다 새 말을 그 수정 시각으로 `.times` 에 적어 둔다.
    키 = 질문·누구·글·같은 글 몇 번째. 글을 고치면 새 말로 친다. first(서버 시작) 때 `.times` 가 없는 옛 문서의 말은 '' = 모름."""
    f = d / ".times"
    try:
        old = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = None
    at = "" if old is None and first else datetime.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
    cur = {}
    for _, e, key in ekeys(blocks):
        e["at"] = cur[key] = (old or {}).get(key, at)
    if cur != old:
        write(f, json.dumps(cur))


def ekeys(blocks):
    """말마다 (블록, 말, 키) — 키 = 질문·누구·글·같은 글 몇 번째. `.times`(받은 시각)와 `.read`(읽은 것)가 같이 쓴다."""
    n = collections.Counter()
    for b in blocks:
        for e in b.get("entries", ()):
            k = f"{b.get('id', MEMO)}|{e['who']}|{e['text']}"
            n[k] += 1
            yield b, e, hashlib.sha1(f"{k}|{n[k]}".encode()).hexdigest()[:12]


# ── 읽음 표시 ────────────────────────────────────────────────────────────────
# 11-23 사용자 "내용갱신이 됐는데 뭐가 됐는지 알수없어서 … 갱신된건 표시해주고 내가 읽으면 표시가 없어지면" · "그 알림이 있기전까지는 끝난작업에도 안들어가는거야".
# 사용자가 작업을 열면(또는 화면에서 쓰면) 그때 문서를 `.read` 에 찍어 둔다 — 말 키·본문 줄 지문·질문 id·지금 줄·끝 여부.
# 문서가 그 뒤 바뀌면 찍어 둔 것과 견줘 무엇이 새로 생겼는지 목록·작업 화면에 보인다. 이 PC·폰이 같은 파일이라 한쪽에서 읽으면 둘 다 꺼진다.

def mdlines(b):
    """md 블록의 (줄 번호, 절 제목, 지문) — 빈 줄·코드 펜스(그림)는 뺀다: 화면이 거기엔 표시를 달 수 없다."""
    ls, sec, out = b["text"].split("\n"), "", []
    for i, (ln, fz) in enumerate(zip(ls, fences(ls))):
        if fz or not ln.strip() or re.match(r"^\s*\|?\s*:?-{3,}", ln):   # 표 구분 줄(|---|)은 글이 아니다
            continue
        if re.match(r"^##\s", ln):
            sec = ln.lstrip("#").strip()
        out.append((i, sec, hashlib.sha1(ln.strip().encode()).hexdigest()[:10]))
    return out


def snap(meta, body, blocks):
    return {"keys": [k for *_, k in ekeys(blocks)], "lines": [x for b in blocks if b["type"] == "md" for *_, x in mdlines(b)],
            "items": [b["id"] for b in blocks if b["type"] == "item"], "now": doing(brief(body)), "done": meta.get("status", "") in DONE}


def mark_read(d):
    meta, body = split((d / "task.md").read_text(encoding="utf-8", errors="replace"))
    write(d / ".read", json.dumps(snap(meta, body, parse(body)), ensure_ascii=False))


def news(d, meta, body, blocks, mtime):
    """읽은 뒤 바뀐 것 — 없으면 None. 말·질문 블록에 `new`, md 블록에 새 줄 번호 `new` 를 단다(작업 화면 표시).
    ponytail: 줄 지문은 글만 본다 — 똑같은 줄이 다른 곳에 또 생기면 새 줄로 안 친다."""
    r = d / ".read"
    try:
        if r.stat().st_mtime >= mtime:
            return None
        old = json.loads(r.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"labels": ["새 작업"], "now": False}
    except (OSError, ValueError):
        return None
    keys, lines, items = set(old.get("keys", ())), set(old.get("lines", ())), set(old.get("items", ()))
    answers = 0
    for b, e, k in ekeys(blocks):
        if k not in keys:
            e["new"] = True
            answers += e["who"] == "claude"
    qs = [b["id"] for b in blocks if b["type"] == "item" and b["id"] not in items]
    for b in blocks:
        if b["type"] == "item":
            b["new"] = b["id"] in qs
        elif b["type"] == "md":
            b["new"] = [i for i, _, x in mdlines(b) if x not in lines]
    summ = sum(sec == "요약" and x not in lines for b in blocks if b["type"] == "md" for _, sec, x in mdlines(b))
    rest = sum(sec != "요약" and x not in lines for b in blocks if b["type"] == "md" for _, sec, x in mdlines(b))
    now = doing(brief(body)) != old.get("now")
    labels = (["끝남"] if meta.get("status", "") in DONE and not old.get("done") else []) + \
             (["지금 줄"] if now else ["요약"] if summ else []) + ([f"새 질문 {', '.join(qs)}"] if qs else []) + \
             ([f"새 답 {answers}"] if answers else []) + ([f"본문 {rest}줄"] if rest else [])
    return {"labels": labels, "now": now} if labels else None


_stamped = {}


def stamp_all(first=False):
    """바뀐 문서만 다시 읽어 새 말에 시각을 단다 — chan_loop 가 1.5초마다(세션이 쓴 순간에 가깝게)."""
    for tid in all_ids():
        f = BOARD / tid / "task.md"
        if tid.startswith("txt:") or not f.is_file():
            continue
        if _stamped.get(tid) != f.stat().st_mtime:
            keep_said(f.parent)
            fixed, n = fix_dup_ids(f.read_text(encoding="utf-8", errors="replace"))
            if n:   # 바뀐 번호를 사용자 말 기록에 받아들인다 — 안 그러면 keep_said 가 '사라진 말'로 보고 앞 질문에 되살린다
                write(f, fixed)
                keep_said(f.parent, accept=True)
                print(f"[번호] {tid}: 겹친 질문 번호 {n}개를 다음 번호로", flush=True)
            m = _stamped[tid] = f.stat().st_mtime
            stamp(f.parent, parse(split(f.read_text(encoding="utf-8", errors="replace"))[1]), m, first)


# ── 사용자 말 지키기 ─────────────────────────────────────────────────────────
# 11-24 사용자 Q1=A(보드 '보드-사용자말-지키기'): 세션이 문서를 통째로 다시 쓰다 `->` 줄과 `## 메모` 칸을 날렸다(11-24 09:2x ci/cd).
# `.said` = 마지막으로 본 사용자 말(질문 id·글)과 네 칸. 사용자 화면(/api/*)이 쓴 것은 그대로 받아들이고(자기 말은 고치고 지울 수 있다),
# 그 밖의 쓰기(세션 Edit·Write, 맥 put, 편집기)에서 사라진 말은 원래 질문(없어졌으면 메모) 끝에, 사라진 칸은 제자리에 되돌린다.
# 표시 `⇒ (보드) …` 는 되살린 말 *앞*에 둔다 — 뒤에 두면 마지막 말이 세션 것이 돼 '세션 답 없음'·내 차례가 꺼진다.
SECS = ("요약", "정할 것", "알려 드릴 것", MEMO)
_said_lock = threading.Lock()


def said_now(text):
    body = split(text)[1]
    lines = body.split("\n")
    secs = [ln[3:].strip() for ln, fz in zip(lines, fences(lines)) if not fz and ln.startswith("## ") and ln[3:].strip() in SECS]
    # 말 단위가 아니라 줄 단위 — 이어 쓴 `->` 줄은 한 말로 묶이는데, 세션이 그 사이에 `⇒` 를 끼우면 묶음이 갈라져
    # 아무것도 안 지웠는데 '사라졌다'로 봤다(11-24 다섯 작업에 같은 말이 두 번 — 보드 '이슈').
    words = [[b.get("id", MEMO), ln] for b in parse(body) for e in b.get("entries", ()) if e["who"] == "me"
             for ln in e["text"].split("\n")]
    return {"v": 2, "secs": secs, "words": words}


def restore(text, secs, words):
    """사라진 칸(secs)을 다음 칸 앞(없으면 끝)에, 사라진 말 줄(words = [질문 id, 줄])을 그 질문(없으면 메모) 끝에 넣는다."""
    lines = text.split("\n")
    for i, s in enumerate(SECS):
        if s in secs:
            at = next((j for j, ln in enumerate(lines) if ln.startswith("## ") and ln[3:].strip() in SECS[i + 1:]), None)
            if at is None:
                while lines and not lines[-1].strip():
                    lines.pop()
                lines += ["", "## " + s, ""]
            else:
                lines[at:at] = ["## " + s, ""]
    text = "\n".join(lines)
    ids = {b["id"] for b in parse(split(text)[1]) if b["type"] == "item"} | {MEMO}
    for bid in dict.fromkeys(b for b, _ in words):
        add = ["", "⇒ (보드) 세션이 지운 사용자 말을 되살렸습니다" + ("" if bid in ids else f" — {bid} 이 없어져 메모로 옮김")]
        add += [("-> " + t) if t else "->" for b, t in words if b == bid]
        text = append_lines(text, bid if bid in ids else MEMO, add)
    return text


def keep_said(d, accept=False):
    """사라진 사용자 말·칸을 되살리고 `.said` 를 지금 문서로 맞춘다. accept = 사용자 화면이 쓴 것(되살리지 않고 받아들임)."""
    f, s = d / "task.md", d / ".said"
    with _said_lock:
        if not f.is_file():
            return
        text = f.read_text(encoding="utf-8", errors="replace")
        cur = said_now(text)
        try:
            old = json.loads(s.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = None
        if old and old.get("v") == 2 and not accept:   # 옛 말 단위 기록(v 없음)은 견주지 않고 새로 적기만
            gone = collections.Counter(map(tuple, old["words"])) - collections.Counter(map(tuple, cur["words"]))
            secs = [x for x in old["secs"] if x not in cur["secs"]]
            if gone or secs:
                text = restore(text, secs, [list(k) for k in gone.elements()])
                write(f, text)
                cur = said_now(text)
        if cur != old:
            write(s, json.dumps(cur, ensure_ascii=False))


def send(d, items, text=None):
    """[보내기] 기록. 배달 전에 또 보내면 합치고, 보낸 글(said)도 둔다 — 배달 글은 배달할 때 문서에서 만드는데 세션이 일하는 중이면
    보드가 쉴 때까지 들고 있고, 그 사이 세션의 ⇒ 가 그 말 뒤에 붙으면 문서만 봐선 안 보인다(12-08 #478 Q2 '카드안에 카드는별로인듯' 빈 배달)."""
    old = {}
    if unread(d):
        try:
            old = json.loads((d / ".sent").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
    said = old.get("said", []) + ([[i, text] for i in items] if text else [])
    (d / ".sent").write_text(json.dumps({"at": now(), "items": list(dict.fromkeys(old.get("items", []) + items)), "said": said},
                                        ensure_ascii=False), encoding="utf-8")
    if text and ISSUE_USER.search(text):
        issue(d.name, "사용자가 문제·불만을 말함", text)


def slug(title):
    """제목 → 작업 이름(폴더). 한글·영숫자만 남기고 나머진 '-', 겹치면 -2, -3."""
    base = re.sub(r"[^0-9A-Za-z가-힣]+", "-", title).strip("-")[:40].strip("-") or "task"
    tid, n = base, 2
    while (BOARD / tid).exists():
        tid, n = f"{base}-{n}", n + 1
    return tid


def assign(sid, title, text, bell=False):
    """[＋ 새 작업] — 사용자가 고른 세션에 작업 문서를 만들어 주고 채널로 바로 깨운다(11-12 사용자 "테스크 보드에서 세션이랑 주제 추가해서 테스크 만드는거").
    할 일은 `## 메모` 에 사용자 말(->)로, 머리 `from: board`(세션이 첫 답을 달기 전까지 배달 글에 '새 작업' 안내). 붙인 사진은 대기실 → 작업 img/."""
    s = next((s for _, _, s in chan_info()[0] if s.get("sessionId") == sid), None)
    if not s:
        raise KeyError("그 세션은 지금 깨울 수 없습니다 — 목록을 새로 불러 주세요")
    title = " ".join(title.split())[:120]
    if not title or not text.strip():
        raise ValueError("제목과 할 일을 적어 주세요")
    tid = slug(title)
    d = BOARD / tid
    d.mkdir(parents=True)
    for rel in set(re.findall(r"!\[[^\]]*\]\((img/[^)\s/]+)\)", text)):
        src = BOARD / ".staging" / rel
        if src.is_file():
            (d / "img").mkdir(exist_ok=True)
            os.replace(src, d / rel)
    doc = TEMPLATE.format(title=title, session=s.get("name", ""), summary="사용자가 Task Board 에서 맡김 — 메모의 할 일을 읽고 시작 전")
    doc = set_meta(set_meta(doc, "sid", sid), "from", "board")
    if s.get("_remote"):
        doc = set_meta(doc, "remote", s["_remote"])
    write(d / "task.md", add_answer(doc, MEMO, text))
    if bell:
        (d / ".bell").touch()
    mark_read(d)
    send(d, [MEMO], text)
    return tid


def is_local(meta):
    """문서 머리 `local: yes` — 회사 내부 자료(결재 번호·금액·사람 이름 등)가 있어 밖에서 보는 문(터널)으로는 안 보여 주는 작업.
    2026-11-04 회사 결재 문서를 다루는 작업에서 요청됨(그땐 아티팩트로 안 보내기). 이 PC 화면엔 그대로 보인다."""
    return meta.get("local", "").lower() in ("yes", "true", "1", "예")


# ── 슬랙: 밖에서 볼 때 로그인 코드 · 🔔 끝 알림 ──────────────────────────────
_slack = {}


def slack(text):
    """BOARD_SLACK_EMAIL 의 슬랙 DM 으로 보낸다 — 운영보드 로그인과 같은 길(users.lookupByEmail → chat.postMessage)."""
    if not (SLACK_TOKEN and (SLACK_EMAIL or SLACK_USER)):
        raise RuntimeError("슬랙 설정 없음(SLACK_BOT_TOKEN · BOARD_SLACK_EMAIL 또는 BOARD_SLACK_USER)")

    def call(method, **params):
        req = urllib.request.Request("https://slack.com/api/" + method, data=urllib.parse.urlencode(params).encode(),
                                     headers={"Authorization": "Bearer " + SLACK_TOKEN})
        with urllib.request.urlopen(req, timeout=10) as r:
            j = json.load(r)
        if not j.get("ok"):
            raise RuntimeError(f"슬랙 {method}: {j.get('error')}")
        return j
    if "uid" not in _slack:
        _slack["uid"] = SLACK_USER or call("users.lookupByEmail", email=SLACK_EMAIL)["user"]["id"]
    call("chat.postMessage", channel=_slack["uid"], text=text)


_rang = {}   # 작업 → 마지막으로 보내 본 시각 — 슬랙이 실패하면 1분 뒤 다시


def ring_done():
    """🔔 를 누른 작업(`.bell`)이 끝이 되면 슬랙 DM 한 번 보내고 `.bell` 을 지운다 — chan_loop 가 돈다.
    지금 알림은 이것 하나뿐이다(11-12 사용자 "아예 알림빼고 … 알림버튼 눌러서 그 테스크 끝나면 알림오도록")."""
    for f in list(BOARD.glob("*/.bell")):
        d = f.parent
        try:
            meta, body = split((d / "task.md").read_text(encoding="utf-8", errors="replace"))
        except OSError:
            f.unlink(missing_ok=True)
            continue
        if meta.get("status", "") not in DONE or time.time() - _rang.get(d.name, 0) < 60:
            continue
        _rang[d.name] = time.time()
        try:
            slack(f"✅ Task Board · {meta.get('title') or d.name} — 끝났습니다\n{doing(brief(body))}\n{url(d.name, public=True)}")
            f.unlink(missing_ok=True)
            print(f"[🔔] {d.name} 슬랙 보냄", flush=True)
        except (OSError, RuntimeError, ValueError, KeyError) as e:
            print(f"[🔔] {d.name}: {e}", flush=True)


_done_seen = {}           # 작업 → (문서 mtime, 끝이었나) — 진행 중 → 끝 으로 바뀌는 순간만 잡는다
_pops = queue.Queue()


def watch_done(first=False):
    """작업이 끝이 되는 순간 이 PC 화면 위에 배너(popup.py) — 모든 작업(🔔 와 상관없이). 서버 시작 때(first)는 기록만 한다.
    11-12 사용자 "세션이 끝날 때마다 알림이 … 너무 자주" → 턴마다 뜨던 turn-notify 대신 작업이 끝날 때만, "엄청 화려하게 · 세션마다 달라도"."""
    for tid in all_ids():
        f = BOARD / tid / "task.md"
        if tid.startswith("txt:") or not f.is_file():
            continue
        m = f.stat().st_mtime
        old = _done_seen.get(tid)
        if old and old[0] == m:
            continue
        meta, body = split(f.read_text(encoding="utf-8", errors="replace"))
        done = meta.get("status", "") in DONE
        _done_seen[tid] = (m, done)
        if done and not first and old is not None and not old[1] and POPUP:
            _pops.put({"title": meta.get("title") or tid, "session": meta.get("session", ""), "now": doing(brief(body)),
                       "at": datetime.datetime.now().strftime("%H:%M"), "url": url(tid), "theme": banner_theme(meta.get("session", ""))})


def short_name(session):
    return re.sub(r"\s*\[[0-9a-f]+\]\s*$", "", session or "").strip()


def banner_file(session):
    """세션이 꾸민 '끝' 배너 — $BOARD_DIR/.banners/<세션 이름>.json(11-12 사용자 "각 세션한테 배너 디자인하라그래 자기 색깔에 맞게").
    세션마다 파일 하나라 14곳이 동시에 고쳐도 안 부딪친다. 이름 기준 — 다시 띄워 sid·ref 가 바뀌어도 그대로."""
    return BOARD / ".banners" / ((re.sub(r"[/\\\0]", "_", short_name(session)) or "unknown") + ".json")


def banner_theme(session):
    """{emoji, colors[3], heads[], confetti[], css} 중 있는 것 — 잘못된 파일이면 기본 모양(빈 dict)."""
    try:
        f = banner_file(session)
        v = json.loads(f.read_text(encoding="utf-8")) if f.stat().st_size < 20_000 else {}
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def gui_env():
    """배너 창을 띄울 환경 — 화면(DISPLAY·XAUTHORITY)은 띄울 때마다 systemd 사용자 환경에서 읽는다.
    11-18: 서버가 부팅 때 로그인보다 먼저 떠서 DISPLAY 없이 시작했고, 시작 때 한 번 본 값으로 배너를 꺼 둔 채 돌았다(조용히 안 뜸)."""
    env = dict(os.environ)
    try:
        out = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    for ln in out.splitlines():
        k, _, v = ln.partition("=")
        if k in ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY"):
            env[k] = v
    return env


def pop_loop():
    """배너를 하나씩 — 둘이 겹치지 않게 앞의 것이 닫힌 뒤 다음 것."""
    here = pathlib.Path(__file__).resolve().parent
    while True:
        data = _pops.get()
        env = gui_env()
        if not env.get("DISPLAY"):
            print(f"[배너] 화면 없음(로그인 전?) — {data.get('title')} 건너뜀", flush=True)
            continue
        try:
            r = subprocess.run([sys.executable, str(here / "popup.py"), json.dumps(data, ensure_ascii=False)], env=env,
                               timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if r.returncode:   # 11-17: 버리던 오류 — 이틀 동안 배너가 안 뜬 걸 아무도 몰랐다
                print(f"[배너] 실패 {r.returncode}: {(r.stderr or '').strip()[-300:]}", flush=True)
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"[배너] {e}", flush=True)


def _logins():
    """로그인한 기기 — sha256(쿠키 값) → 만료 시각. 쿠키 값 자체는 어디에도 남기지 않는다."""
    try:
        v = json.loads(LOGINS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: e for k, e in v.items() if e > time.time()}


def _save_logins(v):
    LOGINS.parent.mkdir(parents=True, exist_ok=True)
    tmp = LOGINS.with_name("." + LOGINS.name + ".tmp")
    tmp.write_text(json.dumps(v), encoding="utf-8")
    tmp.chmod(0o600)
    os.replace(tmp, LOGINS)


def logged_in(token):
    return bool(token) and hashlib.sha256(token.encode()).hexdigest() in _logins()


# ── 채널: [보내기]를 세션에 바로 넣는다 ──────────────────────────────────────
# 세션은 이 서버의 /mcp(HTTP MCP, 이름 board)에 붙고, `--dangerously-load-development-channels server:board` 로 띄운
# 세션만 Claude Code 가 받아 깨어난다. 세션마다 프로세스를 띄우지 않는다 — 이 서버 하나가 모든 연결을 맡는다.
CHAN = "board"
CHAN_HELP = ('Task Board 에서 사용자가 [보내기]를 누르면 <channel source="board" task="<작업>"> 로 그 작업의 답·메모가 온다. '
             "사용자가 직접 보낸 것이니 채팅 답과 같이 다룬다 — 본문 끝 안내대로 task.md 를 다시 읽고 반영한다. "
             "이 세션은 board wait 를 걸지 않는다.")
IN_SERVER = False
_chans = {}            # MCP 세션 id → {"pid": Claude 프로세스, "q": 열린 스트림의 큐 또는 None}
_chans_lock = threading.Lock()
_cinfo = {"at": 0.0, "v": ([], {})}


def _proc(pid, name):
    return pathlib.Path(f"/proc/{pid}/{name}").read_bytes()


def claude_session(pid):
    """Claude Code 가 <설정 폴더>/sessions/<pid>.json 에 적는 세션 정보(sessionId·name). 아니면 None."""
    try:
        env = dict(x.split("=", 1) for x in _proc(pid, "environ").decode(errors="replace").split("\0") if "=" in x)
        cfg = pathlib.Path(env.get("CLAUDE_CONFIG_DIR") or HOME / ".claude")
        return json.loads((cfg / "sessions" / f"{pid}.json").read_text(encoding="utf-8")) | {"_dir": str(cfg)}
    except (OSError, ValueError, TypeError):
        return None


def claude_pid(pid=None):
    """이 프로세스를 띄운 Claude 세션의 pid — 부모를 거슬러 올라가 세션 파일이 있는 곳."""
    pid = pid or os.getppid()
    for _ in range(8):
        if pid <= 1:
            return None
        if claude_session(pid):
            return pid
        try:
            pid = int(_proc(pid, "stat").decode().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return None
    return None


def chan_on(pid):
    """채널을 켜고 띄운 세션인가 — 플래그 없이 붙은 연결에 넣으면 Claude Code 가 조용히 버린다."""
    try:
        return f"server:{CHAN}".encode() in _proc(pid, "cmdline").split(b"\0")
    except OSError:
        return False


def chan_info():
    """([(MCP 세션 id, pid, 세션 정보)] 넣을 수 있는 연결, {세션 이름: 살아 있는 수}). 2초 캐시."""
    if time.time() - _cinfo["at"] < 2:
        return _cinfo["v"]
    if IN_SERVER:
        with _chans_lock:
            conns = [(m, c["pid"], _peer(c)) for m, c in _chans.items() if c["q"] is not None]
    else:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/channels", timeout=2) as r:
                conns = [(x[0], x[1], x[2] if len(x) > 2 else None) for x in json.load(r)]
        except (OSError, ValueError):
            conns = []
    live = [(m, p, r) for m, p, r in conns if r] + [(m, p, s) for m, p, r in conns if not r and chan_on(p) and (s := claude_session(p))]
    names = {}
    for _, _, r in live:
        if r.get("_remote"):
            names[r.get("name", "")] = names.get(r.get("name", ""), 0) + 1
    for sd in {pathlib.Path(s["_dir"]) for _, _, s in live if s.get("_dir")} | {HOME / ".claude"}:
        for f in (sd / "sessions").glob("*.json"):
            if pathlib.Path(f"/proc/{f.stem}").exists():
                try:
                    n = json.loads(f.read_text(encoding="utf-8")).get("name", "")
                except (OSError, ValueError):
                    continue
                names[n] = names.get(n, 0) + 1
    _cinfo.update(at=time.time(), v=(live, names))
    return live, names


def _peer(c):
    """다른 PC 문으로 붙은 연결이면 그 세션 정보(chan_info 의 세션 자리), 이 PC 연결이면 None."""
    return {"sessionId": c.get("sid", ""), "name": c.get("name", ""), "_remote": c["remote"]} if c.get("remote") else None


def chan_targets(meta):
    """이 작업을 받을 연결 — 문서의 sid 와 같은 세션, 없으면 이름이 하나뿐인 세션(같은 이름이 여럿이면 안 보낸다: 잘못 가느니 안 간다).
    머리 `remote: <이름>` 문서는 그 다른 PC 연결에만, 없는 문서는 이 PC 연결에만 — 다른 PC 쪽이 sid·이름을 이 PC 세션 것으로 대도 못 받는다."""
    live, names = chan_info()
    rem = meta.get("remote", "")
    live = [x for x in live if x[2].get("_remote", "") == rem]
    if rem:
        names = collections.Counter(s.get("name", "") for _, _, s in live)
    sid = meta.get("sid", "")
    hit = [m for m, _, s in live if sid and s.get("sessionId") == sid]
    name = re.sub(r"\s*\[[0-9a-f]+\]\s*$", "", meta.get("session", ""))
    if not hit and name and names.get(name) == 1:
        hit = [m for m, _, s in live if s.get("name") == name]
    return hit


def chan_here():
    """이 명령을 부른 세션이 채널로 [보내기]를 바로 받는가."""
    pid = claude_pid()
    return bool(pid) and any(p == pid for _, p, _ in chan_info()[0])


def wait_hint(tids):
    if chan_here():
        return "이 세션은 채널로 연결돼 있어 [보내기]가 바로 들어온다 — board wait 는 걸지 않는다."
    return f"이 세션은 채널이 없다 — board wait {' '.join(tids)} 를 Bash run_in_background 로 건다(채널을 켜고 다시 띄우면 필요 없다)."


def claim(f):
    """문서에 이 세션 id 를 적는다 — 채널이 이름 대신 id 로 세션을 찾게(이름은 겹치고 바뀐다)."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    text = f.read_text(encoding="utf-8")
    if sid and split(text)[0].get("sid") != sid:
        write(f, set_meta(text, "sid", sid))


def chan_busy(c):
    """그 세션이 지금 한 차례(턴)를 도는 중인가 — 그때 넣으면 Claude Code 가 'NOT from your user — 외부 채널'을 붙여 끼워 넣고
    자동 권한 검사가 그 말을 사용자 승인으로 안 본다(12-07 #457: 일하는 중 받은 '하라고 지금'·'ㄱ' 이 세 번 막히고, 쉴 때 받은 #460 'A' 는 통과).
    그래서 쉬는 순간까지 안 넣는다 — 새 차례로 들어가 사용자 말이 된다. 'shell' 은 쉬는데 백그라운드 셸만 도는 상태, 'waiting' 은 차례 안의 확인 창."""
    if c.get("remote"):
        return False   # ponytail: 다른 PC 세션 상태는 못 본다 — 거기 문이 상태를 실어 오면 그때
    s = claude_session(c["pid"])
    if not s:
        return False
    if s.get("status") in ("busy", "waiting"):
        return True
    # 막 넣은 말을 아직 안 집었다 — 넣은 뒤로 상태가 한 번도 안 바뀌었으면 쉬는 중이어도 기다린다. 12-07 #459: 쉬는 순간 #384·#459 를
    # 같은 회차에 넣어 #459(Q5·Q6 'A')가 #384 차례에 끼어 막혔다. 30초 넘게 안 바뀌면(말을 못 받았다) 기다리지 않는다.
    put = c.get("put", 0)
    return time.time() - put < 30 and s.get("statusUpdatedAt", 0) / 1000 < put


def _chan_put(hits, tid, content):
    """넣은 곳 수. 일하는 중인 세션엔 안 넣는다(chan_busy) — 0 이면 부른 쪽이 들고 있다 다시 부른다(deliver 1.5초, PR 알림 회차마다)."""
    msg = {"jsonrpc": "2.0", "method": "notifications/claude/channel", "params": {"content": content, "meta": {"task": tid}}}
    sent = 0
    with _chans_lock:
        for m in hits:
            if _chans.get(m, {}).get("q") is not None and not chan_busy(_chans[m]):
                _chans[m]["q"].put(msg)
                _chans[m]["put"] = time.time()
                sent += 1
    return sent


def _peek(m, tid, d):
    """일하는 중인 세션에 '사용자가 방금 보낸 말'을 바로 보여 준다 — 정식 배달(승인으로 쳐지는 것)은 그대로 쉬는 순간(chan_busy).
    12-08 #479: 세션이 10분 일하는 동안 질문이 보드에 묶여 "내가 물어본거 왜 대답을 안해?" — 들고만 있으면 세션은 모른다.
    보낼 때마다 한 번(.sent 판 = mtime). 들어가면 Claude Code 가 'NOT from your user' 를 붙이니 답만 하고 승인으로 쓰지 않게 적는다."""
    try:
        key = str((d / ".sent").stat().st_mtime_ns)
        p = d / ".peeked"
        if p.exists() and p.read_text(encoding="utf-8") == key:
            return False
        said = json.loads((d / ".sent").read_text(encoding="utf-8")).get("said", [])
    except (OSError, ValueError):
        return False
    no = no_of(tid)
    lines = "\n".join(f"  {k}: {t.strip()[:600]}" for k, t in said if t.strip()) or "  (답·단추 — 문서에서 확인)"
    content = (f"(보드 미리 알림 — 일하는 중에 사용자가 {'#%s ' % no if no else ''}{tid} 에 보냈다. 정식 배달은 이 차례가 끝난 뒤 따로 온다."
               f" 사용자가 기다리지 않게 하던 일 사이에 지금 board say {no or tid} --memo(질문 답이면 --answer)로 답하거나, 길면 '받음 — 무엇을 끝내고 답함' 부터."
               f" 이 알림은 승인으로 쓰지 않는다 — 승인이 필요한 일은 정식 배달을 받고)\n{lines}")
    msg = {"jsonrpc": "2.0", "method": "notifications/claude/channel", "params": {"content": content, "meta": {"task": tid}}}
    with _chans_lock:
        c = _chans.get(m)
        if not c or c.get("q") is None or c.get("remote") or (claude_session(c["pid"]) or {}).get("status") not in ("busy", "waiting"):
            return False   # 쉬는데 막 넣은 말을 아직 안 집은 때(chan_busy 의 30초)는 곧 정식 배달이 간다 — 미리 알림은 일하는 중에만
        c["q"].put(msg)
    p.write_text(key, encoding="utf-8")
    print(f"[채널] {tid} 미리 알림", flush=True)
    return True


def deliver():
    """안 읽힌 [보내기]를 그 작업 세션에 넣고 읽음 처리. 채널이 없는 세션 것은 그대로 둔다(board wait 가 받는다).
    한 세션에 갈 것이 여럿이면 한 덩어리로 넣는다 — 따로 넣으면 둘째부터 첫째 차례 도중에 들어가 승인으로 안 쳐진다(12-07 #459)."""
    by = {}   # 연결 → [(작업, 폴더, 글)]
    for tid in all_ids():
        if tid.startswith("txt:"):
            continue
        try:
            f, d = resolve(tid)
            if not unread(d):
                continue
            hits = chan_targets(split(f.read_text(encoding="utf-8", errors="replace"))[0])
            text = report_text(tid, d, channel=True) if hits else ""
            for m in hits:
                by.setdefault(m, []).append((tid, d, text))
        except (KeyError, OSError, ValueError) as e:
            print(f"[채널] {tid}: {e}", flush=True)
    got = {}
    for m, xs in by.items():
        if _chan_put([m], ",".join(t for t, _, _ in xs), "\n\n".join(x for _, _, x in xs)):
            for tid, d, _ in xs:
                got[tid] = (d, got.get(tid, (d, 0))[1] + 1)
        else:
            for tid, d, _ in xs:
                _peek(m, tid, d)
    for tid, (d, n) in got.items():
        (d / ".seen").write_text(now(), encoding="utf-8")
        print(f"[채널] {tid} → {n}곳", flush=True)


# ── 이상한 상황 → 보드 담당 세션(12-08 #483) ──────────────────────────────────────────────
# 사용자 "뭔가 이슈있는 상황 나올때마다 니가 리포트받아서 수정하던지 패싱하던지 해야할듯 매번내가 이렇게 알려주는게 아니고".
# 받는 곳 = 문서 머리 `issues: yes` 인 작업. 세션 글(say)·사용자 글(send)·오래 무응답을 잡아 그 작업 세션에 '(보드 자동 리포트)'.
ISSUE_SAY = [(re.compile(r"['\"‘“]ㄱ+['\"’”]\s*(?:을|를|으로|로|라고|만)?\s*(?:보내|쓰|써|입력|눌|올)"), "사용자에게 특정 낱말('ㄱ')을 요구함 — 답은 아무 말이나 된다(12-07 #474)"),
             (re.compile(r"정정\s*[:：]|틀렸습니다|잘못 (?:전했|알려|말씀)"), "세션이 앞서 한 말을 정정함 — 틀린 걸 전했다"),
             (re.compile(r"⛔"), "세션이 막힘(⛔) — 같은 막힘이 되풀이되면 구조로 풀 것")]
QUOTED = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"|‘[^’\n]*’|“[^”\n]*”|`[^`\n]*`")
ISSUE_USER = re.compile(r"왜\s*(?:대답|답|안|못)|대답도|답이\s*없|안\s*되잖|또\s*(?:안|이래|그러)|몇\s*번째|이상한데|딱딱|패싱|매번\s*내가|이런\s*케이스")
ISSUE_LATE = 600   # 사용자 말이 배달된 뒤 이만큼(초) 세션 답이 없으면 리포트 — "답은 바로"(12-08)
_issue_late = set()


def issue_inbox():
    for tid in all_ids():
        if tid.startswith("txt:"):
            continue
        try:
            f, d = resolve(tid)
            meta = split(f.read_text(encoding="utf-8", errors="replace"))[0]
        except (KeyError, OSError, ValueError):
            continue
        if meta.get("issues") == "yes":
            return tid, d, meta
    return None


def issue(tid, why, text):
    """리포트 한 줄을 쌓는다 — say(세션 프로세스)에서도 서버에서도 부른다. 보내기는 서버 회차(issue_poll)."""
    box = issue_inbox()
    if not box or tid == box[0]:
        return
    with (BOARD / ".issues.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": now(), "tid": tid, "why": why, "text": " ".join(text.split())[:300]}, ensure_ascii=False) + "\n")


def issue_poll():
    """쌓인 리포트를 받는 곳 세션에 넣는다(일하는 중이어도 — 승인 아닌 알림). 못 넣으면 다음 회차에 다시. 오래 무응답도 여기서 잡는다."""
    box = issue_inbox()
    if not box:
        return
    for tid in all_ids():
        if tid.startswith("txt:") or tid == box[0]:
            continue
        try:
            d = resolve(tid)[1]
            s = summary(tid)
            seen = (d / ".seen").stat().st_mtime
        except (KeyError, OSError, ValueError, TypeError):
            continue
        key = (tid, seen)
        if (s.get("late") and not s.get("unread") and s.get("status") not in DONE and ISSUE_LATE < time.time() - seen < 7200   # 옛 작업은 안 봄
                and key not in _issue_late):
            _issue_late.add(key)
            issue(tid, f"사용자 말에 {ISSUE_LATE // 60}분 넘게 세션 답 없음", "; ".join(s.get("asks", [])) or "(질문·메모 — 문서 확인)")
    log, pos = BOARD / ".issues.jsonl", BOARD / ".issues.pos"
    try:
        lines = log.read_text(encoding="utf-8").splitlines()
        at = int(pos.read_text(encoding="utf-8")) if pos.exists() else 0
    except (OSError, ValueError):
        return
    new = [json.loads(x) for x in lines[at:] if x.strip()]
    if not new:
        return
    no = no_of(box[0])
    body = "\n".join(f"- #{no_of(r['tid']) or ''} {r['tid']} ({r['at'][11:]}): {r['why']}\n  글: {r['text']}" for r in new)
    msg = {"jsonrpc": "2.0", "method": "notifications/claude/channel", "params": {"meta": {"task": box[0]}, "content":
           f"(보드 자동 리포트 — 사용자가 보낸 말이 아니다. 사용자가 캡처로 알려 주지 않게 보드가 잡은 이상한 상황, #{no})\n{body}\n"
           f"→ 보드·스킬로 막을 일이면 고치고, 그 세션 몫이면 그 세션에 넘기고(ListAgents → SendMessage), 아무 일 아니면 넘김. 고쳤거나 넘겼을 때만 board say {no} --report 로 한 줄 — 받는 작업은 닫혀 있어도 되고(리포트는 계속 온다), 아무 일 아닌 건 안 남긴다(남기면 사용자 목록에 '새'로 다시 뜬다, 12-08 #483 '계속 띄워놓는거야?')."}}
    sent = 0
    with _chans_lock:
        for m in chan_targets(box[2]):
            c = _chans.get(m)
            if c and c.get("q") is not None:
                c["q"].put(msg); sent += 1
    if sent:
        pos.write_text(str(len(lines)), encoding="utf-8")
        print(f"[리포트] {len(new)}건 → #{no}", flush=True)


_ev = {"n": 0, "cond": threading.Condition()}


def watch_sig():
    """보드가 바뀌었나 — 작업 폴더·task.md·.sent·.seen 의 mtime, 세션 상태, 채널 연결·바쁨. 무엇이 바뀌었는지는 모른다(화면이 목록을 다시 받는다).
    작업 485개에 약 10ms — 목록 한 번(0.19초·518KB)보다 훨씬 싸다."""
    out = []
    try:
        names = sorted(e.name for e in os.scandir(BOARD) if e.is_dir())
    except OSError:
        names = []
    for n in names:
        for f in ("", "/task.md", "/.sent", "/.seen"):
            try:
                out.append(os.stat(f"{BOARD}/{n}{f}").st_mtime_ns)
            except OSError:
                out.append(0)
    with _chans_lock:
        ch = sorted((m, chan_busy(c)) for m, c in _chans.items() if c["q"] is not None)
    return hash((tuple(names), tuple(out), tuple(sorted(live().items())), tuple(ch)))


def watch_loop(interval=0.4):
    """바뀌면 /api/events 로 화면에 바로 알린다 — 화면의 2초 묻기 대신(12-08 #478 ④ "바뀌면 바로 밀어 줌")."""
    last = None
    while True:
        try:
            sig = watch_sig()
            if sig != last:
                last = sig
                with _ev["cond"]:
                    _ev["n"] += 1
                    _ev["cond"].notify_all()
        except Exception as e:   # 지킴이가 죽으면 화면이 2초 묻기로만 돈다 — 죽지 않게
            print(f"[watch] {e}", flush=True)
        time.sleep(interval)


def chan_loop(interval=1.5):
    while True:
        time.sleep(interval)
        try:
            deliver()
            if int(time.time() / interval) % 7 == 0:   # 10초쯤마다
                issue_poll()
            stamp_all()
            watch_done()
            ring_done()
            with _chans_lock:
                for m in [m for m, c in _chans.items() if c["q"] is None and (
                        time.time() - c.get("at", 0) > 60 if c.get("remote") else not pathlib.Path(f"/proc/{c['pid']}").exists())]:
                    del _chans[m]
        except Exception as e:   # 이 줄이 죽으면 [보내기]가 다시 아무에게도 안 간다
            print(f"[채널] {e!r}", flush=True)


# ── PR 지켜보기 ──────────────────────────────────────────────────────────────
# 12-07 사용자(#452): 작업에서 올린 PR 번호·상태를 보드에서 보고, 충돌·검사 실패·AI 리뷰 결과(통과여도)·머지가 나면 세션이 대응하게.
# 묶기(작업 폴더 `.prs`, 한 줄에 하나): PR 만들기 뒤 훅(`board pr-hook`) · `board say --pr` · 진행 중 문서의 'PR #N'(내가 연 열린 PR 중
# 아직 어느 작업에도 안 묶인 것). 상태는 `.prs.json`(서버만 씀), 바뀌면 그 작업 세션에 채널로 '(보드 자동 알림)'.
PR_URL = re.compile(r"github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")
PR_REF = re.compile(r"(?:\bPR\s*#|/pull/)(\d{2,6})\b")
PR_REPO = CFG.get("BOARD_PR_REPO", "")   # 번호만 적힌 PR 의 저장소(owner/repo) — 없으면 번호만으론 안 묶는다
PR_EVERY = 120
PR_JQ = ('.author.login as $a | {n: .number, title: .title, url: .url, state: .state, sha: .headRefOid, conflict: (.mergeable == "CONFLICTING"),'
         ' checks: [.statusCheckRollup[]? | {name: (.name // .context), st: (if (.conclusion // "") != "" then .conclusion else (.state // .status) end)}],'
         ' talk: (([.comments[]? | select(.author.login != "github-actions" and .author.login != $a)] | length)'
         ' + ([.reviews[]? | select(.author.login != "github-actions" and .author.login != $a)] | length))}')
FAIL = {"FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR"}
OKS = {"SUCCESS", "SKIPPED", "NEUTRAL"}


def pr_key(s):
    """'1724' · '#1724' · 'owner/repo#1724' · PR 주소 → 'owner/repo#1724'."""
    s = s.strip()
    if m := PR_URL.search(s):
        return f"{m.group(1)}#{m.group(2)}"
    repo, _, n = s.rpartition("#")
    if not n.isdigit():
        raise ValueError(f"PR 번호가 아닙니다: {s}")
    if not (repo or PR_REPO):
        raise ValueError(f"저장소를 모릅니다 — owner/repo#{n} 로 쓰거나 설정에 BOARD_PR_REPO")
    return f"{repo or PR_REPO}#{n}"


def prs(d):
    f = d / ".prs"
    return list(dict.fromkeys(f.read_text(encoding="utf-8").split())) if f.is_file() else []


def pr_bind(d, keys, move=True):
    """작업(d)에 PR 을 묶는다. move = 다른 작업에 묶여 있으면 거기서 뺀다(한 PR 은 한 작업 — 두 세션이 같은 PR 을 고치지 않게)."""
    if move:
        for tid in all_ids():
            o = BOARD / tid
            if not tid.startswith("txt:") and o != d and set(keys) & set(prs(o)):
                pr_unbind(o, keys)
    (d / ".prs").write_text("\n".join(dict.fromkeys(prs(d) + keys)) + "\n", encoding="utf-8")


def pr_unbind(d, keys):
    (d / ".prs").write_text("".join(k + "\n" for k in prs(d) if k not in keys), encoding="utf-8")


def pr_state(d):
    try:
        return json.loads((d / ".prs.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def open_prs(d):
    """아직 열린 묶인 PR. 보드가 본 상태가 OPEN(아직 못 봤으면 열린 것)이면 gh 로 한 번 더 본다 — 방금 머지됐을 수 있다."""
    st, out = pr_state(d), []
    for k in prs(d):
        if st.get(k, {}).get("state", "OPEN") == "OPEN":
            repo, _, n = k.rpartition("#")
            if (gh("pr", "view", n, "-R", repo, "--json", "state", "--jq", ".state") or "OPEN").strip() == "OPEN":
                out.append(k)
    return out


def not_done(d):
    """12-07 #476 Q1=A(사용자 '왜 끝냈어? 아직 머지전인데', 12-04): 묶인 PR 이 열려 있으면 세션은 못 닫는다 — 머지·닫힘 알림이 오면 정리하고 닫는다.
    사용자 화면의 [끝]은 막지 않는다."""
    return " ".join("#" + k.rpartition("#")[2] for k in open_prs(d)) if d is not None else ""


def pr_view(d):
    """화면용 — 묶인 PR 마다 마지막으로 본 상태(아직 못 봤으면 key 만)."""
    st = pr_state(d)
    return [{"key": k} | st.get(k, {}) for k in prs(d)]


def gh(*args):
    try:
        r = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=40)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def pr_fetch(key):
    repo, n = key.rsplit("#", 1)
    out = gh("pr", "view", n, "-R", repo, "--json", "number,title,url,state,author,mergeable,headRefOid,statusCheckRollup,comments,reviews", "--jq", PR_JQ)
    try:
        p = json.loads(out) if out else None
    except ValueError:
        return None
    if p:
        ch = p.pop("checks")
        rv = next((c["st"] for c in ch if c["name"] == "review"), None)
        p |= {"fail": [c["name"] for c in ch if c["st"] in FAIL and c["name"] != "review"],
              "run": [c["name"] for c in ch if c["st"] not in FAIL | OKS],
              "review": None if rv in (None, "SKIPPED", "NEUTRAL") else "ok" if rv == "SUCCESS" else "fail" if rv in FAIL else "run"}   # 건너뜀 = test 가 깨져 리뷰가 안 돈 것
    return p


def pr_events(old, new):
    """직전 상태(old, 처음이면 None) → new 에서 세션이 손볼 것. 처음 볼 땐 지금 막힌 것(충돌·실패)만."""
    if new["state"] != "OPEN":
        return ["머지됨" if new["state"] == "MERGED" else "닫힘(머지 안 됨)"] if old and old.get("state") == "OPEN" else []
    first, old = old is None, old or {}
    same = old.get("sha") == new["sha"]
    ev = ["충돌 남"] if new["conflict"] and not old.get("conflict") else []
    if fail := [c for c in new["fail"] if not (same and c in old.get("fail", []))]:
        ev.append("검사 실패: " + ", ".join(fail))
    if not first and new["review"] in ("ok", "fail") and not (same and old.get("review") == new["review"]):
        ev.append("AI 리뷰 나옴: " + ("통과" if new["review"] == "ok" else "수정 요청"))
    if not first and new["talk"] > old.get("talk", 0):
        ev.append(f"사람 댓글·리뷰 {new['talk'] - old.get('talk', 0)}개 새로")
    return ev


def pr_note(tid, key, p, ev):
    todo = ("브랜치·워크트리를 정리하고(pr-cycle) 이 작업에 남은 게 없으면 board done." if ev[0] == "머지됨" else
            "pr-cycle 대로 확인하고 대응한다 — 충돌은 develop 에 맞춰 풀고, 검사 실패는 로그로 원인을 찾아 고치고, AI 리뷰는 통과여도 지적을 끝까지 읽어 "
            "문제될 것이 있는지 판단한다. 고칠 것은 고쳐 push, 새 결정이 필요하면 이 작업에 질문으로.")
    return (f"(보드 자동 알림 — 사용자가 보낸 말이 아니다) Task Board #{no_of(tid)} {tid} 의 PR {key}「{p.get('title', '')[:60]}」: "
            + " · ".join(ev) + f"\n→ {todo} 한 일은 board say {no_of(tid)} 로 남긴다.\n{p.get('url', '')}")


def pr_resend(tid, key, p, meta):
    """못 받은 알림(그때 듣는 세션이 없었음)은 세션이 다시 붙을 때까지 회차마다 다시 보낸다 — 세션이 꺼져 있었다고 PR 문제가 묻히지 않게(12-07 #452)"""
    n = p.get("note")
    if not n or n.get("sent"):
        return False
    sent = _chan_put(chan_targets(meta), tid, pr_note(tid, key, p, n["ev"] + [f"({n['at']} 에 난 일 — 그때 세션이 꺼져 있었거나 일하는 중이라 지금 넣음)"]))
    if sent:
        n["sent"] = sent
        print(f"[PR] {tid} {key}: 못 받은 알림 다시 → 세션 {sent}곳", flush=True)
    return bool(sent)


_pr_ambig = set()


def pr_poll():
    owned, docs = {}, []
    for tid in all_ids():
        d = BOARD / tid
        if tid.startswith("txt:") or not (d / "task.md").is_file():
            continue
        meta, body = split((d / "task.md").read_text(encoding="utf-8", errors="replace"))
        docs.append((tid, d, meta, body))
        for k in prs(d):
            owned.setdefault(k, tid)
    out = PR_REPO and gh("pr", "list", "-R", PR_REPO, "--author", "@me", "--state", "open", "--json", "number", "--jq", "[.[].number]")
    mine = set(json.loads(out)) if out else set()
    # 문서에 적힌 'PR #N' 자동 묶기 — 훅이 없던 세션·손으로 올린 PR 도 지켜보게. 진행 중 문서가 끝난 문서보다 먼저(PR 올리고
    # 바로 board done 한 작업도 잡게), 같은 급에 둘 이상이면 안 묶는다 — 12-07 실측 PR 60개 중 12개가 여러 작업에 적혀 있었고
    # 이름순으로 고르면 남의 작업(예: 충돌 풀기 작업)으로 알림이 간다. 그때는 그 세션의 `say --pr`·PR 만들기 훅이 묶는다.
    refs = {}
    for tid, d, meta, body in docs if mine else ():
        for n in dict.fromkeys(PR_REF.findall(body)):
            k = f"{PR_REPO}#{n}"
            if int(n) in mine and k not in owned:
                refs.setdefault(k, []).append((meta.get("status", "") in DONE, tid, d))
    for k, cands in refs.items():
        top = [c for c in cands if c[0] == min(c[0] for c in cands)]
        if len(top) == 1:
            pr_bind(top[0][2], [k], move=False)
            owned[k] = top[0][1]
            print(f"[PR] {top[0][1]}: 문서에서 {k} 묶음", flush=True)
        elif k not in _pr_ambig:
            _pr_ambig.add(k)
            print(f"[PR] {k}: 여러 작업({', '.join(c[1] for c in top)})에 적혀 있어 안 묶음", flush=True)
    for tid, d, meta, body in docs:
        keys = prs(d)
        if not keys:
            continue
        st, changed = pr_state(d), False
        for k in keys:
            old = st.get(k)
            if old and old.get("state") != "OPEN":
                changed |= pr_resend(tid, k, old, meta)
                continue
            new = pr_fetch(k)
            if not new:
                continue
            ev = pr_events(old, new)
            if ev:
                sent = _chan_put(chan_targets(meta), tid, pr_note(tid, k, new, ev))
                new["note"] = {"at": now(), "ev": ev, "sent": sent}
                print(f"[PR] {tid} {k}: {' · '.join(ev)} → 세션 {sent}곳", flush=True)
            elif old and old.get("note"):
                new["note"] = dict(old["note"])
                pr_resend(tid, k, new, meta)
            if new != old:
                st[k], changed = new, True
        if changed:
            write(d / ".prs.json", json.dumps(st, ensure_ascii=False))


def pr_loop():
    while True:
        try:
            pr_poll()
        except Exception as e:   # 한 번 실패로 지켜보기가 멈추지 않게
            print(f"[PR] {e!r}", flush=True)
        time.sleep(PR_EVERY)


def cmd_pr_hook(a):
    """PostToolUse(Bash) 훅 — PR 만들기가 찍은 PR 주소를 이 세션의 진행 중 작업(가장 최근에 고친 것)에 묶는다."""
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        return
    if "gh pr create" not in str((ev.get("tool_input") or {}).get("command", "")):
        return
    keys = sorted({f"{m.group(1)}#{m.group(2)}" for m in PR_URL.finditer(json.dumps(ev.get("tool_response"), ensure_ascii=False))})
    if not keys:
        return
    sid, mine = ev.get("session_id", ""), []
    for tid in all_ids():
        f = BOARD / tid / "task.md"
        if not tid.startswith("txt:") and f.is_file():
            meta = split(f.read_text(encoding="utf-8", errors="replace"))[0]
            if sid and meta.get("sid") == sid and meta.get("status", "") not in DONE:
                mine.append((f.stat().st_mtime, tid))
    if mine:
        tid = max(mine)[1]
        pr_bind(BOARD / tid, keys)
        msg = (f"보드: PR {', '.join(keys)} 을 Task Board #{no_of(tid)} {tid} 에 묶었다 — 충돌·검사·AI 리뷰·머지를 보드가 지켜보고 바뀌면 이 세션에 알린다."
               f" 다른 작업 것이면 `board say <그 번호> --pr <N>`(옮겨 묶임).")
    else:
        msg = f"보드: PR {', '.join(keys)} 을 묶을 진행 중 작업이 이 세션에 없다 — `board say <번호> --pr <N>` 로 묶어야 보드가 상태를 지켜본다."
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}, ensure_ascii=False))


# ── 서버 ─────────────────────────────────────────────────────────────────────

def usage():
    """Claude 한도(5시간·7일) — 화면 하단 한 줄(11-12 사용자 "전체 사용량만", "남은 기간"). 상태줄(~/.claude/statusline.sh)이
    세션마다 USAGE/<sid>.json 에 rate_limits 를 남긴다. 창마다 가장 늦은 초기화 시각의 값 중 최댓값을 고른다 — 쉬던 세션이
    옛 값으로 다시 그려도 덮이지 않게. 단 최근 10분 안에 쓴 파일만 — 같은 창에서도 사용량이 줄 때가 있다(11-17 초기화)."""
    now, best, files = time.time(), {}, []
    for f in USAGE.glob("*.json"):
        try:
            mt = f.stat().st_mtime
            if now - mt > 8 * 86400:   # 7일 창보다 오래된 세션 파일은 쓸모없다
                f.unlink()
                continue
            files.append((mt, json.loads(f.read_text())))
        except (OSError, ValueError):
            continue
    top = max((mt for mt, _ in files), default=0)
    for mt, d in files:
        if mt < top - 600:   # 최근 10분 안에 안 쓴 세션 값은 뺀다 — 11-17 같은 창인데 86%→22% 로 줄어(한도 초기화) 11-16 옛 86% 가 계속 이겼다
            continue
        for k in ("five_hour", "seven_day"):
            try:
                r, pct = float(d[k]["resets_at"]), float(d[k]["used_percentage"])
            except (KeyError, TypeError, ValueError):   # 그 창이 없는 요금제(울트라는 5시간 창이 없다)·빈 값
                continue
            if r <= now:   # 지난 창의 옛 값 — 새 값이 올 때까지 안 보인다('초기화됨'이 남아 있지 않게)
                continue
            b = best.get(k)
            if b is None or r > b["resets_at"] + 60 or (abs(r - b["resets_at"]) <= 60 and pct > b["used_percentage"]):
                best[k] = {"resets_at": r, "used_percentage": pct, "at": mt}
    return best


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, body, ctype="application/json; charset=utf-8", code=200, headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        headers, cache = dict(headers or {}), "no-store"
        if code == 200 and self.command == "GET":
            # 받은 것과 같으면 304(본문 없음) — 바깥 주소는 미국 엣지를 거쳐 요청 하나가 0.4~3.9초라, 2초마다 목록 130KB 를 다시 받지 않게.
            # no-cache = 저장은 하되 쓸 때마다 서버에 물어본다 — 로그아웃되면 401 이라 저장본이 보이지 않는다
            tag = '"%s"' % hashlib.sha1(data).hexdigest()[:16]
            cache = headers.pop("Cache-Control", "private, no-cache")
            headers["ETag"] = tag
            if self.headers.get("If-None-Match") == tag:
                code, data = 304, b""
        if self.public():
            headers.setdefault("Strict-Transport-Security", "max-age=31536000")   # 한 번 https 로 온 브라우저는 다음에 http 로 안 온다
        if ctype.startswith("text/html"):
            headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")   # 다른 사이트가 보드를 틀에 넣고 [보내기]를 누르게 꾀지 못하게
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def end_headers(self):
        if self.public():   # 검색·AI 수집 로봇이 밖 이름을 긁어 색인·학습하지 않게 — 오늘 연 사내 도구 이름에 GPTBot 이 한 시간에 392건(12-08 #496 Q8)
            self.send_header("X-Robots-Tag", "noindex, nofollow, noarchive")
        super().end_headers()

    def public(self):
        """밖에서 보는 문(BOARD_PUBLIC_PORT)으로 온 요청인가 — 그 문은 Cloudflare 터널만 붙는다(127.0.0.1 에만 연다)."""
        return getattr(self.server, "public", False)

    def remote(self):
        """다른 PC 문(BOARD_REMOTE_PORT)으로 온 요청인가 — 그 PC 로 SSH 역방향 터널이 붙는다(127.0.0.1 에만 연다)."""
        return getattr(self.server, "remote", False)

    def plain(self):
        """밖의 문에 http(평문)로 왔나 — Cloudflare 가 손님 쪽 방식을 Cf-Visitor 로 알려 준다. http 면 코드·쿠키가 평문으로 오간다(12-08 #496)."""
        return self.public() and '"scheme":"http"' in (self.headers.get("Cf-Visitor") or "").replace(" ", "")

    def ip(self):
        return (self.headers.get("Cf-Connecting-Ip") if self.public() else None) or self.client_address[0]

    def cookie(self):
        c = http.cookies.SimpleCookie()
        try:
            c.load(self.headers.get("Cookie") or "")
        except http.cookies.CookieError:
            return ""
        return c["board"].value if "board" in c else ""

    def page(self, tpl, msg="", code=200):
        self.reply(tpl.replace("<!--e-->", msg).encode(), "text/html; charset=utf-8", code=code)

    def gate(self, path):
        """이 PC 문(BOARD_PORT, 127.0.0.1 만)은 그대로. 밖의 문은 슬랙 코드로 로그인한 기기만, 채널(/mcp)은 로그인해도 안 된다 —
        [보내기]가 세션 15개에 '사용자 말'로 들어가고 세션은 이 PC 에서 명령을 실행한다.
        다른 PC 문은 토큰(Bearer)이 맞는 요청만, 그리고 채널(/mcp)과 /remote/ 만 — 그 PC 엔 CI 러너 같은 다른 것도 돌아서
        자기 문서(머리 remote: <이름>) 밖은 못 보고, [보내기]·남의 문서·목록 전체는 없다."""
        if self.remote():
            auth = self.headers.get("Authorization") or ""
            r = remotes().get(hashlib.sha256(auth[7:].encode()).hexdigest()) if auth.startswith("Bearer ") else None
            if not r or not (path == "/mcp" or path.startswith("/remote/")):
                self.reply({"error": "다른 PC 문 — 토큰이 맞는 /mcp·/remote/ 요청만"}, code=403)
                return False
            self.rname = r["name"]
            return True
        if path.startswith("/remote/"):
            self.reply({"error": "다른 PC 문에서만"}, code=403)
            return False
        if not self.public():
            # 이 PC 문도 브라우저로 연 다른 사이트가 두드릴 수 있다 — text/plain POST 는 미리 묻기(preflight) 없이 오고 서버는 본문을 JSON 으로 읽는다.
            # 그러면 아무 웹페이지가 [보내기]로 세션에 '사용자 말'을 넣는다(11-12 점검). 주소(Host)가 이 PC 이름이 아니면(DNS 리바인딩) 막고,
            # 쓰기 요청에 Origin 이 붙어 왔으면 이 PC 화면에서 온 것만 받는다(Claude Code·curl·board 명령은 Origin 을 안 붙인다).
            local = ("localhost", "127.0.0.1", "::1")
            host = urllib.parse.urlsplit("//" + (self.headers.get("Host") or "")).hostname
            origin = self.headers.get("Origin")
            if host not in local or (self.command != "GET" and origin is not None and urllib.parse.urlsplit(origin).hostname not in local):
                self.reply({"error": "이 PC 화면에서 온 요청이 아닙니다"}, code=403)
                return False
            return True
        if self.plain():
            if self.command in ("GET", "HEAD"):
                self.reply(b"", code=301, headers={"Location": (PUBLIC_URL or "https://" + (self.headers.get("Host") or "")) + self.path})
            else:
                self.reply({"error": "https 로만"}, code=403)
            return False
        if path == "/robots.txt":   # 로그인 없이 — 수집 로봇에게 전부 막힘을 알린다(12-08 #496 Q8)
            self.reply(b"User-agent: *\nDisallow: /\n", "text/plain; charset=utf-8")
            return False
        if path in ("/mcp", "/api/channels"):
            self.reply({"error": "이 PC 에서만"}, code=403)
            return False
        origin = self.headers.get("Origin")   # Origin: null(샌드박스 틀·파일)도 다른 사이트로 친다 — 예전엔 빈 값으로 읽혀 통과했다(12-08 #496)
        if self.command == "POST" and origin is not None and urllib.parse.urlparse(origin).netloc not in {self.headers.get("Host"), urllib.parse.urlparse(PUBLIC_URL).netloc} - {"", None}:
            self.reply({"error": "다른 사이트에서 온 요청"}, code=403)   # 쿠키가 SameSite=Lax 라 원래 안 실리지만 한 겹 더
            return False
        if logged_in(self.cookie()):
            return True
        if path in ("/", "/index.html"):
            self.page(LOGIN)
        else:
            self.reply({"error": "로그인이 필요합니다 — 화면을 새로고침해 주세요"}, code=401)
        return False

    def login_code(self):
        """슬랙 DM 으로 6자리 코드 — 1분에 한 번, 1시간에 10번까지(아무나 눌러 슬랙을 울리지 못하게), 한 IP 는 1시간에 3번(남이 다 써서 내가 못 받지 않게)."""
        t, ip = time.time(), self.ip()
        with _auth_lock:
            if len([w for w in _auth["wrong"] if t - w < 86400]) >= DAY_WRONG:
                return self.page(LOGIN, "오늘 틀린 코드가 너무 많아 하루 막았습니다 — 이 PC 의 보드는 그대로 됩니다", 429)
            sent = [s for s in _auth["sent"] if t - s < 3600]
            _auth["by_ip"] = {k: v for k, v in ((k, [s for s in v if t - s < 3600]) for k, v in _auth["by_ip"].items()) if v}
            if len(_auth["by_ip"].get(ip, [])) >= 3:
                return self.page(LOGIN, "이 주소에서는 1시간에 3번까지입니다 — 잠시 뒤 다시", 429)
            if sent and t - sent[-1] < 60:
                return self.page(CODE, "방금 보냈습니다 — 슬랙 DM 을 확인해 주세요")
            if len(sent) >= 10:
                return self.page(LOGIN, "1시간에 10번까지입니다 — 잠시 뒤 다시", 429)
            code = f"{secrets.randbelow(10 ** 6):06d}"
            try:
                slack(f"Task Board 로그인 코드: {code} (5분 안에 입력). 직접 요청하지 않았다면 무시하세요 — 코드 없이는 못 들어옵니다.")
            except (OSError, RuntimeError, ValueError, KeyError) as e:
                print(f"[로그인] 슬랙 실패: {e}", flush=True)
                return self.page(LOGIN, "슬랙으로 못 보냈습니다 — PC 의 서버 로그를 봐 주세요", 502)
            _auth.update(code=hashlib.sha256(code.encode()).hexdigest(), exp=t + 300, tries=0, sent=sent + [t])
            _auth["by_ip"][ip] = _auth["by_ip"].get(ip, []) + [t]
        self.page(CODE)

    def login(self, raw):
        """코드가 맞으면 이 기기에 3달짜리 쿠키. 한 코드에 5번 틀리면 그 코드는 버리고, 같은 IP 가 5번 틀리면 10분 막는다.
        IP 를 바꿔 가며 맞히는 건 24시간 틀림 DAY_WRONG 번에서 전부 막고, 10번·상한에 슬랙으로 알린다."""
        ip, t, alert = self.ip(), time.time(), None
        n, until = _fails.get(ip, (0, 0))
        if t < until:
            return self.page(CODE, "여러 번 틀려 10분 동안 막혔습니다", 429)
        with _auth_lock:
            _auth["wrong"] = [w for w in _auth["wrong"] if t - w < 86400]
            if len(_auth["wrong"]) >= DAY_WRONG:
                return self.page(LOGIN, "오늘 틀린 코드가 너무 많아 하루 막았습니다 — 이 PC 의 보드는 그대로 됩니다", 429)
        code = re.sub(r"\D", "", dict(urllib.parse.parse_qsl(raw.decode(errors="replace"))).get("code", ""))
        with _auth_lock:
            ok = bool(_auth["code"]) and t < _auth["exp"] and hmac.compare_digest(hashlib.sha256(code.encode()).hexdigest(), _auth["code"])
            if ok:
                _auth["code"] = ""
            else:
                _auth["tries"] += 1
                if _auth["tries"] >= 5:
                    _auth["code"] = ""
                _auth["wrong"].append(t)
                if len(_auth["wrong"]) in (10, DAY_WRONG):
                    alert = f"⚠ Task Board 밖의 문: 24시간 안에 틀린 로그인 코드 {len(_auth['wrong'])}번(마지막 IP {ip}) — " + ("이제 하루 동안 로그인을 막습니다" if len(_auth["wrong"]) >= DAY_WRONG else "누가 코드를 맞히려는 중일 수 있습니다")
            if ok:
                tok = secrets.token_urlsafe(32)
                v = _logins()
                v[hashlib.sha256(tok.encode()).hexdigest()] = t + KEEP
                _save_logins(v)
        if not ok:
            if alert:
                try:
                    slack(alert)
                except (OSError, RuntimeError, ValueError, KeyError) as e:
                    print(f"[로그인] 경보 슬랙 실패: {e}", flush=True)
            _fails[ip] = (0, t + 600) if n + 1 >= 5 else (n + 1, 0)
            return self.page(CODE, "코드가 틀렸거나 지났습니다", 401)
        _fails.pop(ip, None)
        self.reply(b"", code=303, headers={
            "Location": "/", "Set-Cookie": f"board={tok}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={KEEP}"})

    def hidden(self, tid):
        """밖의 문에선 `local: yes` 작업을 없는 작업처럼."""
        return self.public() and not tid.startswith("txt:") and is_local(split(resolve(tid)[0].read_text(encoding="utf-8", errors="replace"))[0])

    def mcp_post(self, raw):
        """board MCP — 도구 없이 채널만. 처음 붙을 때 Claude Code 가 X-Board-Pid(board channel-headers)로 자기 pid 를 알린다."""
        msg = json.loads(raw or b"{}")
        if not isinstance(msg, dict) or msg.get("id") is None:      # 알림·응답·묶음은 받기만
            return self.reply(b"", code=202)
        m, mid, hdr = msg.get("method"), msg["id"], {}
        if m == "initialize":
            sid = os.urandom(16).hex()
            try:
                pid = int(self.headers.get("X-Board-Pid") or 0)
            except ValueError:
                pid = 0
            with _chans_lock:
                _chans[sid] = {"pid": pid, "q": None} | self.peer_info()
            hdr["Mcp-Session-Id"] = sid
            # 2026-07-28 판(modern)은 서버가 먼저 보낼 길이 없어 Claude Code 가 채널을 안 붙인다 — 그 전 판으로 답한다
            out = {"protocolVersion": "2025-06-18", "capabilities": {"experimental": {"claude/channel": {}}},
                   "serverInfo": {"name": CHAN, "version": "1"}, "instructions": CHAN_HELP}
            out = {"jsonrpc": "2.0", "id": mid, "result": out}
        elif m == "ping":
            out = {"jsonrpc": "2.0", "id": mid, "result": {}}
        else:
            out = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"없는 메서드: {m}"}}
        self.reply(out, headers=hdr)

    def peer_info(self):
        """다른 PC 연결이면 그쪽 세션 — 토큰의 이름 + 그 PC 의 board channel-headers 가 보낸 세션 id·이름."""
        if not self.remote():
            return {}
        return {"remote": self.rname, "sid": self.headers.get("X-Board-Sid", ""), "name": self.headers.get("X-Board-Name", ""), "at": time.time()}

    def own(self, tid):
        """다른 PC 문: 그 이름의 문서(머리 remote: <이름>)만."""
        f, d = resolve(tid)
        if d is None or split(f.read_text(encoding="utf-8", errors="replace"))[0].get("remote") != self.rname:
            raise KeyError(tid)
        return f, d

    def remote_get(self, path, q):
        if path == "/remote/list":
            mine = [t for t in all_ids() if not t.startswith("txt:") and self.owns(t)]
            return self.reply([{k: s.get(k) for k in ("id", "no", "title", "status", "mine", "now")} for s in map(summary, mine)])
        f, d = self.own(q["id"])
        if path == "/remote/raw":
            return self.reply({"text": f.read_text(encoding="utf-8"), "mtime": f.stat().st_mtime})
        if path == "/remote/file":
            g = (d / q["path"]).resolve()
            if d.resolve() in g.parents and g.is_file():
                return self.reply(g.read_bytes(), "application/octet-stream")
        raise KeyError(path)

    def owns(self, tid):
        try:
            return bool(self.own(tid))
        except (KeyError, OSError):
            return False

    def remote_post(self, path, b):
        if path == "/remote/new":
            tid = str(b.get("id", ""))
            if not re.fullmatch(r"[\w-]{1,80}", tid):
                raise ValueError("작업 이름은 글자·숫자·- 만(80자까지)")
            d = BOARD / tid
            if (d / "task.md").exists():
                return self.reply({"error": f"이미 있습니다: {tid}"}, code=409)
            d.mkdir(parents=True, exist_ok=True)
            doc = TEMPLATE.format(title=" ".join(str(b.get("title", "")).split())[:120] or tid,
                                  session=b.get("session") or self.rname, summary=b.get("summary") or "막 시작함")
            if b.get("sid"):
                doc = set_meta(doc, "sid", b["sid"])
            write(d / "task.md", set_meta(doc, "remote", self.rname))
            return self.reply({"id": tid, "url": url(tid), "public": url(tid, True) if PUBLIC_URL else ""})
        f, d = self.own(b["id"])
        text = f.read_text(encoding="utf-8")
        if path == "/remote/raw":
            if f.stat().st_mtime != b.get("mtime"):
                return self.reply({"error": "그사이 문서가 바뀌었습니다(사용자가 썼을 수 있음) — board pull 뒤 다시 고쳐 주세요"}, code=409)
            new = set_meta(str(b["text"]), "remote", self.rname)   # 다른 이름으로 바꿔 남의 연결로 보내지 못하게
            if b.get("sid"):   # 그 PC 세션을 다시 띄우면 id 가 바뀐다 — 올린 세션 것으로(이 PC 의 claim 과 같다)
                new = set_meta(new, "sid", str(b["sid"]))
        elif path == "/remote/status":
            new = set_meta(text, "status", "끝" if b.get("done") else "진행 중")
        else:
            raise KeyError(path)
        if new != text:
            write(f, new)
        return self.reply({"mtime": f.stat().st_mtime})

    def mcp_stream(self):
        """서버 → 세션 스트림(SSE). 연결마다 스레드 하나가 큐를 기다린다 — 세션 쪽 프로세스는 없다."""
        sid = self.headers.get("Mcp-Session-Id", "")
        try:
            pid = int(self.headers.get("X-Board-Pid") or 0)
        except ValueError:
            pid = 0
        with _chans_lock:
            c = _chans.get(sid)
            if c is None and sid and self.remote() and self.headers.get("X-Board-Sid"):
                c = _chans[sid] = {"pid": 0, "q": None} | self.peer_info()
                print(f"[채널] 다시 붙음 {c['remote']} {c['name']}", flush=True)
            elif c is None and sid and pid > 0 and pathlib.Path(f"/proc/{pid}").exists():
                # 서버가 다시 켜진 뒤 세션이 옛 세션 id 로 스트림만 다시 연다 — 404 를 주면 Claude Code 는 두 번 해 보고 포기한다
                # ("SSE GET-stream reconnection exhausted", 11-09 install.sh 재시작에 15곳 전부 끊김). 머리글의 pid 로 받아 준다.
                c = _chans[sid] = {"pid": pid, "q": None}
                print(f"[채널] 다시 붙음 pid {pid}", flush=True)
            if c is not None:
                q = c["q"] = queue.Queue()
        if c is None:
            return self.reply({"error": "없는 MCP 세션 — 다시 initialize"}, code=404)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(b": ok\n\n")
            while True:
                self.wfile.flush()
                try:
                    ev = q.get(timeout=25)
                    self.wfile.write(b"event: message\ndata: " + json.dumps(ev, ensure_ascii=False).encode() + b"\n\n")
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
        except OSError:
            pass
        finally:
            with _chans_lock:
                if _chans.get(sid, {}).get("q") is q:
                    _chans[sid]["q"] = None

    def do_DELETE(self):
        if not self.gate("/mcp"):
            return
        with _chans_lock:
            _chans.pop(self.headers.get("Mcp-Session-Id", ""), None)
        self.reply(b"", code=200)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if not self.gate(u.path):
            return
        try:
            if u.path == "/mcp":
                return self.mcp_stream()
            if self.remote():
                return self.remote_get(u.path, q)
            if u.path == "/api/channels":
                with _chans_lock:
                    return self.reply([[m, c["pid"], _peer(c)] for m, c in _chans.items() if c["q"] is not None])
            if u.path in ("/", "/index.html"):
                return self.reply((WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
            if u.path == "/vendor/ui.js":   # 화면 부품 묶음(React·Motion·구글 공식 A2UI) — tools/vendor.sh 가 만든다, 인터넷 CDN 에 안 기댄다(12-08 #478 Q6)
                return self.reply((WEB / "vendor" / "ui.js").read_bytes(), "text/javascript; charset=utf-8")
            if u.path == "/api/sessions":   # [＋ 새 작업] 에서 고를 세션 — 채널로 지금 깨울 수 있는 것만
                lv, out = live(), {}
                for _, _, ss in chan_info()[0]:
                    if ss.get("sessionId") and ss["sessionId"] not in out:
                        out[ss["sessionId"]] = {"sid": ss["sessionId"], "name": ss.get("name", ""), "live": lv.get(ss["sessionId"])}
                return self.reply(sorted(out.values(), key=lambda x: x["name"]))
            if u.path == "/api/search":
                return self.reply(search(q.get("q", ""), self.hidden))
            if u.path == "/api/usage":
                return self.reply(usage())
            if u.path == "/api/events":   # 바뀌면 바로 'data: n' — 화면은 받으면 목록을 다시 받는다. 25초마다 빈 알림(밖의 문이 조용한 연결을 끊지 않게)
                self.send_response(200)
                for k, v in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-store"), ("X-Accel-Buffering", "no"), ("Connection", "close")):
                    self.send_header(k, v)
                self.end_headers()
                self.close_connection, n = True, _ev["n"]
                try:
                    while True:
                        with _ev["cond"]:
                            _ev["cond"].wait_for(lambda: _ev["n"] != n, timeout=25)
                            m = _ev["n"]
                        self.wfile.write(f"data: {m}\n\n".encode() if m != n else b": ping\n\n")
                        self.wfile.flush()
                        n = m
                except OSError:   # 화면을 닫음
                    return
            if u.path == "/api/tasks":
                return self.reply([s for s in map(summary, all_ids()) if not (self.public() and s.get("local"))])
            if u.path == "/api/task":
                if self.hidden(q["id"]):
                    raise KeyError(q["id"])
                return self.reply(detail(q["id"]))
            if u.path.startswith("/files/"):
                tid, _, rel = urllib.parse.unquote(u.path[len("/files/"):]).partition("/")
                if tid == "_new":   # 새 작업 칸에 붙인 사진(맡기기 전 대기실)
                    d = BOARD / ".staging"
                elif self.hidden(tid):
                    raise KeyError(tid)
                else:
                    _, d = resolve(tid)
                f = (d / rel).resolve()
                if d.resolve() in f.parents and f.is_file():   # ?v=<수정 시각>(화면이 붙인다)이면 그 판은 안 바뀐다 — 다시 묻지도 않게
                    ctype, hd = mimetypes.guess_type(f.name)[0] or "application/octet-stream", {"X-Content-Type-Options": "nosniff"}
                    if ctype in ISOLATE:   # 세션이 둔 HTML 의 스크립트가 같은 출처에서 /api/answer 로 [보내기]를 못 하게(12-08 #496) — 그래서 그 HTML 의 fetch 도 막힌다
                        hd["Content-Security-Policy"] = "sandbox allow-scripts; frame-ancestors 'self'"
                    if q.get("v"):
                        hd["Cache-Control"] = "private, max-age=31536000, immutable"
                    return self.reply(f.read_bytes(), ctype, headers=hd)
        except (KeyError, StopIteration, TypeError, AttributeError):
            pass
        self.reply({"error": "없는 작업·파일"}, code=404)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        n = int(self.headers.get("Content-Length") or 0)
        if u.path in ("/login", "/login/code"):
            raw = self.rfile.read(min(n, 4096))
            if not self.public():
                return self.reply(b"", code=303, headers={"Location": "/"})
            if self.plain():
                return self.reply({"error": "https 로만"}, code=403)
            return self.login(raw) if u.path == "/login" else self.login_code()
        if not self.gate(u.path):
            return
        raw = self.rfile.read(n)
        try:
            if u.path == "/mcp":
                return self.mcp_post(raw)
            if self.remote():
                return self.remote_post(u.path, json.loads(raw or b"{}"))
            if u.path == "/api/logout-all":
                with _auth_lock:
                    _save_logins({})
                return self.reply({"ok": True})
            if u.path == "/api/new":
                b = json.loads(raw or b"{}")
                return self.reply({"id": assign(b.get("sid", ""), b.get("title", ""), b.get("text", ""), bool(b.get("bell")))})
            if u.path == "/api/image":
                if q["id"] == "_new":
                    d = BOARD / ".staging"
                elif self.hidden(q["id"]):
                    raise KeyError(q["id"])
                else:
                    _, d = resolve(q["id"])
                ext = re.sub(r"[^a-z0-9]", "", q.get("ext", "png").lower())[:5] or "png"
                ext = {"jpeg": "jpg", "quick": "mov"}.get(ext, ext)   # 화면은 MIME 뒷말을 보낸다(image/jpeg·video/quicktime)
                if ext not in IMG_EXT:
                    return self.reply({"error": "그림·영상만 붙일 수 있습니다"}, code=415)
                (d / "img").mkdir(parents=True, exist_ok=True)
                name = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "." + ext
                (d / "img" / name).write_bytes(raw)
                return self.reply({"path": "img/" + name})
            body = json.loads(raw or b"{}")
            tid = body["id"]
            if self.hidden(tid):
                raise KeyError(tid)
            f, d = resolve(tid)
            if d is not None:   # 세션이 방금 지운 말이 있으면 사용자 글을 얹기 전에 먼저 되살린다(안 그러면 아래 accept 가 지운 채로 받아들인다)
                keep_said(d)
            text = f.read_text(encoding="utf-8", errors="replace")
            if u.path == "/api/bell":
                if d is None:
                    raise KeyError("txt 문서엔 🔔 가 없습니다")
                (d / ".bell").touch() if body.get("on") else (d / ".bell").unlink(missing_ok=True)
                return self.reply(detail(tid))
            if u.path == "/api/read":   # 사용자가 작업을 열어 봤다
                d and mark_read(d)
                return self.reply({"ok": True})
            if u.path == "/api/raw":
                if f.stat().st_mtime != body.get("mtime"):
                    return self.reply({"error": "그사이 문서가 바뀌었습니다 — 다시 불러온 뒤 고쳐 주세요"}, code=409)
                new = body["text"]
            elif u.path == "/api/answer":
                new = add_answer(text, body["item"], body["text"])
            elif u.path == "/api/status":
                new = set_meta(text, "status", "끝" if body.get("done") else "진행 중")
            else:
                raise KeyError(u.path)
            if d is None and u.path != "/api/raw":
                return self.reply({"error": "txt 문서는 원문 편집만 됩니다"}, code=400)
            if new != text:
                write(f, new)
            if d is not None:   # 사용자가 이 화면에서 쓴 것 — 자기 글을 '새'로 보이지 않게, 고치거나 지운 자기 말은 그대로 받아들인다
                mark_read(d)
                keep_said(d, accept=True)
            if body.get("send") and d is not None:
                send(d, [body.get("item") or MEMO], body.get("text") if u.path == "/api/answer" else None)
            return self.reply(detail(tid))
        except (KeyError, StopIteration, ValueError) as e:
            return self.reply({"error": f"요청 오류: {e}"}, code=400)


def serve():
    global IN_SERVER
    IN_SERVER = True
    BOARD.mkdir(parents=True, exist_ok=True)
    stamp_all(first=True)
    if not (BOARD / ".readbase").exists():   # 읽음 표시 첫 시작 — 있던 작업이 한꺼번에 '새'로 뜨지 않게 지금 것을 읽은 것으로
        for tid in all_ids():
            if not tid.startswith("txt:"):
                mark_read(BOARD / tid)
        (BOARD / ".readbase").touch()
    watch_done(first=True)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=chan_loop, daemon=True).start()
    threading.Thread(target=watch_loop, daemon=True).start()
    threading.Thread(target=pop_loop, daemon=True).start()
    threading.Thread(target=pr_loop, daemon=True).start()
    msg = f"Task Board: http://localhost:{PORT}  (문서 {BOARD})"
    if SLACK_TOKEN and (SLACK_EMAIL or SLACK_USER):   # 밖의 문 — 슬랙 로그인이 없으면 열지 않는다(열어도 아무도 못 들어오지만)
        pub = http.server.ThreadingHTTPServer(("127.0.0.1", PUBLIC_PORT), Handler)
        pub.public = True
        threading.Thread(target=pub.serve_forever, daemon=True).start()
        msg += f" · 밖의 문 127.0.0.1:{PUBLIC_PORT}" + (f" → {PUBLIC_URL}" if PUBLIC_URL else "") + " (슬랙 코드 로그인)"
    if remotes():
        rem = http.server.ThreadingHTTPServer(("127.0.0.1", REMOTE_PORT), Handler)
        rem.remote = True
        threading.Thread(target=rem.serve_forever, daemon=True).start()
        msg += f" · 다른 PC 문 127.0.0.1:{REMOTE_PORT} ({', '.join(sorted(r['name'] for r in remotes().values()))})"
    print(msg, flush=True)
    srv.serve_forever()


# ── 명령 ─────────────────────────────────────────────────────────────────────

TEMPLATE = """---
title: {title}
session: {session}
status: 진행 중
---
## 요약
지금: {summary}

## 정할 것

## 알려 드릴 것

## 메모
"""


def remotes():
    try:
        return json.loads(REMOTES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cmd_remote(a):
    """다른 PC 세션의 문 — 토큰은 파일로만 낸다(화면·기록에 안 남게). 서버를 다시 켜야 문이 열린다."""
    v = {k: r for k, r in remotes().items() if r.get("name") != a.name}
    if a.op == "add":
        if not a.out:
            sys.exit("--out <파일> 이 필요합니다 — 토큰을 화면에 찍지 않습니다")
        tok = secrets.token_urlsafe(32)
        v[hashlib.sha256(tok.encode()).hexdigest()] = {"name": a.name, "at": now()}
        out = pathlib.Path(a.out)
        out.write_text(f"BOARD_REMOTE_URL=http://127.0.0.1:{REMOTE_PORT}\nBOARD_REMOTE_TOKEN={tok}\nBOARD_VIEW_URL={PUBLIC_URL or url()}\n", encoding="utf-8")
        out.chmod(0o600)
    REMOTES.parent.mkdir(parents=True, exist_ok=True)
    write(REMOTES, json.dumps(v, ensure_ascii=False, indent=1))
    REMOTES.chmod(0o600)
    print(f"{a.op} {a.name}" + (f" — 그 PC 의 ~/.config/board/remote.env 로 옮길 것: {a.out}" if a.op == "add" else "")
          + "\n다른 PC 문을 열거나 닫으려면 서버를 다시 켠다(systemctl --user restart board)")


def url(tid="", public=False):
    base = PUBLIC_URL if public and PUBLIC_URL else f"http://localhost:{PORT}"
    return base + "/" + (("#" + urllib.parse.quote(tid)) if tid else "")


def cmd_new(a):
    d = BOARD / a.task
    if "/" in a.task or a.task.startswith("."):
        sys.exit("작업 이름에 / 나 맨 앞 . 은 쓸 수 없습니다")
    if (d / "task.md").exists():
        sys.exit(f"이미 있습니다: {d / 'task.md'}")
    d.mkdir(parents=True, exist_ok=True)
    write(d / "task.md", TEMPLATE.format(title=a.title, session=a.session, summary=a.summary or "막 시작함"))
    claim(d / "task.md")
    print(f"{d / 'task.md'}\n{url(a.task)}\n작업 번호 #{no_of(a.task)} — 채팅 한 줄도 'Task Board #{no_of(a.task)} …' 로\n{wait_hint([a.task])}")


def picked(b, ans):
    """답이 'A'·'ㅇㅋ' 뿐이면 배달 글에 무엇을 골랐는지가 없어 자동 권한 검사가 승인으로 못 본다(12-07 #474: #460 'A' 다음 고치기가
    막힘) — 고른 선택지 글을 같이 싣는다. 사용자는 화면에서 그 선택지를 보고 골랐다."""
    cs = b.get("choices") or []
    m = re.match(r"\s*([A-Za-z](?:\s*[,·/]\s*[A-Za-z])*)(?![A-Za-z])", ans)   # 'A' 또는 여러 개 고르기 'A, C'
    keys = re.findall(r"[A-Za-z]", m.group(1).upper()) if m else []
    got = [c for c in cs if c["key"] in keys] or \
        ([c for c in cs if c["rec"]][:1] if re.match(r"\s*(ㅇㅋ|ㄱ|ok|오케이|좋아|추천)", ans, re.I) else [])
    return "\n    (고른 것 " + " / ".join(f"{c['key']}: {c['text'][:300 // len(got)]}" for c in got) + ")" if got else ""


def report_text(tid, d, channel=False):
    info = json.loads((d / ".sent").read_text(encoding="utf-8"))
    meta, body = split((d / "task.md").read_text(encoding="utf-8"))
    where = f"board pull {tid} 로 받아 고치고 board put {tid}" if meta.get("remote") else d / "task.md"
    no = no_of(tid)
    out = [f"[보냄 {info.get('at', '')}] {'#%s ' % no if no else ''}{tid} — {where}"]
    try:
        if channel and (d / ".peeked").read_text(encoding="utf-8") == str((d / ".sent").stat().st_mtime_ns):
            out.append("  (일하는 중에 '보드 미리 알림'으로 먼저 보인 말이다 — 이미 답했으면 같은 답을 또 쓰지 않는다. 승인이 담긴 말이면 지금부터 승인이다)")
    except OSError:
        pass
    blocks = parse(body)
    stop = re.search(r"^지금:\s*(⛔.*)$", brief(body), re.M)   # 막혀 승인을 기다리는 일 — 사용자는 이 줄을 보고 답한다(12-07 #474)
    if stop:
        out.append(f"  (보낼 때 화면 맨 위에 있던 지금 줄: {stop.group(1)[:400]})")
    if meta.get("from") == "board" and not any(e["who"] == "claude" for b in blocks if b["type"] == "memo" for e in b["entries"]):
        out.append("  (새 작업 — 사용자가 Task Board 에서 이 세션에 맡겼다. 메모의 할 일을 일로 받아 시작한다: 요약 `지금:` 을 고치고,"
                   " 진행·물을 것·결과는 이 문서에, 메모엔 ⇒ 로 '받았다' 한 줄. 끝나면 board done — 둘 다 board say 한 번으로 된다)")
    said = {}
    for k, t in info.get("said", []):
        said.setdefault(k, []).append(t)
    for b in blocks:
        last_me = bool(b.get("entries")) and b["entries"][-1]["who"] == "me"
        # 결정([v])된 질문에 사용자가 덧붙여 보낸 말도 싣는다 — 12-07 #478 Q1 [v] 뒤 '영상분석은했어?' 가 빈 배달로 갔다
        if b["type"] == "item" and (b["turn"] == "claude" or b["id"] in info.get("items", []) and last_me or b["id"] in said):
            ans = tail_me(b) if last_me or b["turn"] == "claude" else "\n".join(said[b["id"]])   # 문서 끝이 세션 ⇒ 면 보낸 글 그대로('받음' 중간 답이면 그 앞 사용자 말)
            out.append(f"  {b['id']}. {b['title']}\n    -> " + ans.replace("\n", "\n    -> ") + picked(b, ans))
        if b["type"] == "memo" and (last_me or MEMO in said):
            head = "메모:" if MEMO in info.get("items", []) else "메모(전에 보낸 것 — 아직 ⇒ 답 없음):"
            ans = tail_me(b) if last_me else "\n".join(said[MEMO])
            out.append(f"  {head}\n    -> " + ans.replace("\n", "\n    -> "))
    if "\n    -> (누름: " in "\n".join(out):   # 세션이 짠 화면의 단추 — 글을 쌓지 말고 그 화면을 바꿔 답한다(A2UI 고리)
        out.append(f"→ (누름: …) 은 세션이 짠 화면의 단추다 — 결과·다음 단계를 그 화면에: board say {no or tid} --ui <Q|메모> '<새 a2ui>'"
                   " (같은 자리가 바뀐다, 누른 뒤 화면엔 '보냄' 표시 중). 설명이 꼭 필요할 때만 --answer 를 같이.")
    if meta.get("remote"):
        out.append("→ task.md 를 다시 읽고 질문마다 ⇒ 로 반영(결정된 건 [v])."
                   " 메모는 '## 메모' 칸의 그 말 바로 아래에 ⇒ 로 답한다 — '알려 드릴 것'·채팅에 대신 쓰지 않는다."
                   " 문서는 통째로 다시 쓰지 말고 고칠 곳만 Edit 한다(-> 줄과 '## 메모' 칸은 지우지 않는다).")
    else:   # 사용자 말은 위에 다 있다 — 다시 읽고 단계마다 Edit 하면 요청마다 대화 전체를 다시 읽는다(11-25)
        out.append(f"→ 반영은 board say {no or tid} 한 번으로(--now · --answer Q1 \"…\" · --decide Q1 · --memo \"…\" · --report · --ask · --done)."
                   " 문서는 앞 내용이 필요할 때만 읽는다. 메모 답은 --memo(그 메모 아래) — '알려 드릴 것'·채팅에 대신 쓰지 않는다.")
    out.append("→ 답은 바로(일이 길면 '받음 — 무엇을 끝내고 답함' 부터). 간단한 건 글 한두 줄, 설명이 필요한 건 표·흐름도·캡처·GIF·a2ui 카드로 보여 준다(board 스킬 '보여 주기').")
    out[-1] += " 채널로 받았으니 board wait 는 걸지 않는다." if channel else " 그리고 board wait 를 다시 건다."
    return "\n".join(out)


def report(tid, d):
    print(report_text(tid, d))


def cmd_wait(a):
    dirs = {}
    for t in a.task:
        _, d = resolve(t)
        if d is None:
            sys.exit(f"txt 문서는 기다릴 수 없습니다: {t}")
        dirs[t] = d
        claim(d / "task.md")
    if chan_here():
        print(wait_hint(a.task) + " 안 읽은 [보내기]가 있으면 곧 채널로 들어온다.")
        return 5
    deadline = time.time() + a.max * 60
    while time.time() < deadline:
        ready = []
        for t, d in dirs.items():
            if unread(d):
                ready.append((t, d))
        if ready:
            for t, d in ready:
                report(t, d)
                (d / ".seen").write_text(now(), encoding="utf-8")
            return 0
        time.sleep(a.poll)
    print(f"{a.max}분 동안 [보내기] 없음 — board wait {' '.join(a.task)} 를 다시 건다.")
    return 3


def close_now(text, tid):
    """닫는데 '지금' 줄이 '끝' 이 아니면 '끝' 으로 바꾸고 리포트 — 12-08 #484 "다됐는데 지금하고있는일 안바꿈"(⛔ 막힘 줄이 끝난 뒤에도 남았다)."""
    now = doing(brief(split(text)[1]))
    if not now or re.search(r"(?<![가-힣])끝(?![가-힣])", now):   # '…여기서는 끝' 처럼 이미 끝이라 쓴 줄은 둔다(12-08 #499 헛리포트), '끝나면' 은 아님
        return text
    issue(tid, "세션이 '지금' 줄을 안 고치고 닫음 — 보드가 '끝'으로 바꿈", now)
    return set_now(text, "끝 — 결과는 '알려 드릴 것'")


def cmd_done(a):
    f, d = resolve(a.task)
    if nums := not_done(d):
        sys.exit(f"끝 안 함: PR {nums} 이 아직 열려 있다 — 머지·닫힘을 보드가 이 세션에 알린다. 그때 정리하고 닫는다(이 작업과 상관없는 PR 이면 board say --unpr).")
    write(f, close_now(set_meta(f.read_text(encoding="utf-8"), "status", "끝"), f.parent.name))
    print(f"끝으로 표시: #{no_of(a.task)} {a.task}")


def _sec(lines, name):
    """## <name> 칸의 (머리 줄, 다음 ## 칸 줄) — 없으면 (None, None). ### 질문은 칸 안이다."""
    fz = fences(lines)
    s = next((i for i, l in enumerate(lines) if not fz[i] and l.startswith("## ") and l[3:].strip() == name), None)
    if s is None:
        return None, None
    return s, next((j for j in range(s + 1, len(lines)) if not fz[j] and re.match(r"#{1,2}\s", lines[j])), len(lines))


def add_to_sec(text, name, new, top):
    """줄들을 칸 맨 위(top) 또는 끝(꼬리 빈 줄 앞)에 넣는다 — 칸이 없으면 SECS 순서 자리에 만든다."""
    lines = text.split("\n")
    s, e = _sec(lines, name)
    if s is None:
        later = [_sec(lines, n)[0] for n in SECS[SECS.index(name) + 1:]]
        at = min([i for i in later if i is not None], default=None)
        if at is None:
            while lines and not lines[-1].strip():
                lines.pop()
            return "\n".join(lines + ["", "## " + name] + new + [""])
        lines[at:at] = ["## " + name] + new + [""]
        return "\n".join(lines)
    if top:
        lines[s + 1:s + 1] = new
    else:
        k = e
        while k > s + 1 and not lines[k - 1].strip():
            k -= 1
        lines[k:k] = ([""] if k > s + 1 else []) + new + ([""] if k == e else [])
    return "\n".join(lines)


def set_now(text, line):
    """## 요약 의 `지금:` 줄을 바꾼다(없으면 칸 맨 위에)."""
    line = line if line.startswith("지금:") else "지금: " + line
    lines = text.split("\n")
    s, e = _sec(lines, "요약")
    i = None if s is None else next((j for j in range(s + 1, e) if lines[j].startswith("지금:")), None)
    if i is None:
        return add_to_sec(text, "요약", [line], top=True)
    lines[i] = line
    return "\n".join(lines)


def wordy(t, where):
    """세션 말의 첫 줄이 길면 알린다 — 화면은 첫 줄만 보이고 아랫줄은 '자세히'로 접는다(12-07 #478 사용자 "글이 너무많은데?")."""
    for ln in t.strip().split("\n")[:1] + [l for l in t.split("\n") if l.startswith("- ")]:
        if len(ln) > 120:
            print(f"알림: {where} 첫 줄이 {len(ln)}자 — 결론만 한 줄(120자 안)로 쓰고 자세한 건 아랫줄(들여 쓴 '  - …')로. 화면은 아랫줄을 접어 둔다", file=sys.stderr)
            return


def say_lines(t):
    """세션 말 → 빈 줄 + `⇒ 첫 줄` + 빈 줄 없이 이어지는 줄(화면이 한 말로 읽는다).
    앞 빈 줄 = 말 나눔 — 없으면 앞 세션 말에 붙어 한 말풍선·옛 시각으로 보였다(12-08 #483 '고치는중 하고 답이 없는데')."""
    ls = [l for l in t.strip().split("\n") if l.strip()]
    return ["", "⇒ " + re.sub(r"^(?:⇒\s*)+", "", ls[0])] + ls[1:] if ls else []   # 세션이 '⇒ …' 로 넘겨도 하나만(12-07 '⇒ ⇒')


# 12-07 #472: 메모 답이 "(아래 '알려 드릴 것')" 이라 쓰는데 메모는 화면 맨 아래라 실은 위다(문서 44곳). 세션이 기억하지 않아도
# say 가 쓰는 칸 기준(SECS 순서)으로 위·아래를 고친다. 같은 칸 안(Q 끼리)은 순서를 몰라 그대로 둔다.
WHERE = re.compile(r"(?<![가-힣])(아래|위|밑)(?=(?:의|쪽|쪽의)?\s*[\"'‘“「(]?\s*(알려 ?드릴 ?것|정할 ?것|메모|요약|Q\d+))")


def doc_secs(text):
    """문서에 실제로 있는 네 칸의 순서 — 옛 문서 둘(#190·#202)은 '알려 드릴 것'이 '정할 것'보다 위다."""
    ls = text.split("\n")
    return [l[3:].strip() for l, fz in zip(ls, fences(ls)) if not fz and l.startswith("## ") and l[3:].strip() in SECS]


def fix_where(t, here, order=SECS):
    def sub(m):
        n = m.group(2).replace(" ", "")
        there = "정할 것" if n[0] == "Q" or n == "정할것" else "알려 드릴 것" if n == "알려드릴것" else n
        o = order if here in order and there in order else SECS
        return m.group(1) if there == here else "아래" if o.index(there) > o.index(here) else "위"
    return WHERE.sub(sub, t)


VISUAL = re.compile(r"^\s*```(?:mermaid|a2ui)\b|!\[[^\]]*\]\(|^\s*\|.*\|\s*$", re.M)
WALL = 300   # 그림 없이 글만 이만큼(공백 뺀 글자)이면 되돌려 보낸다 — 간단한 건 두세 줄이면 이 안이다


def wall(text):
    """그림(표·흐름도·a2ui·이미지) 없이 글만 길면 그 글자 수, 아니면 0. 12-08 사용자 "텍스트로 쭉쭉쭉보여주는게 아니라 …
    영상도좋고 캡쳐이미지도 좋고" — 세션이 규칙을 까먹어도 board say 를 지나면 걸린다."""
    if not text or VISUAL.search(text):
        return 0
    n = len(re.sub(r"\s", "", re.sub(r"```[\s\S]*?```", "", text)))
    return n if n > WALL else 0


def cmd_say(a):
    """문서 고치기를 명령 한 번에. 세션이 Read·Edit 를 단계마다 따로 부르면 요청마다 대화 전체를 다시 읽는다
    (11-25 실측: 보드 비용의 89% 가 문서 읽기·고치기 단계). 덧붙이기·한 줄 바꾸기만 해서 사용자 `->` 줄은 건드리지 않는다."""
    f, d = resolve(a.task)
    text = f.read_text(encoding="utf-8")
    did, o = [], doc_secs(text)
    if not a.plain:
        for name, t in [("--ask", a.ask), ("--memo", a.memo), ("--report", a.report), *((f"--answer {x[0]}", x[1]) for x in a.answer)]:
            if n := wall(t):
                sys.exit(f"{name}: 그림 없이 글만 {n}자 — 사용자는 글을 쭉 읽지 않는다(12-08). 간단한 건 두세 줄로 줄이고, 설명이 필요한 건"
                         " 표 · 흐름도(```mermaid) · 캡처(![](img/…png)) · 움직이는 GIF · a2ui 카드로 보여 준다(board 스킬 '보여 주기')."
                         " 정말 글이어야 하면(경로·이름 목록 등) --plain")
    for i, t in enumerate([a.now, a.ask, a.memo, a.report, *(x[1] for x in a.answer)]):
        t = t and re.sub(r"```[\s\S]*?```", "", t)   # 그림·코드 안 글은 안 본다(12-08 #484 mermaid 안 ⛔ 를 막힘으로 잡음)
        for rx, why in ISSUE_SAY if t else ():
            # 막힘은 '지금' 줄에서만, 이미 ⛔ 였으면 같은 막힘의 글만 바뀐 것 — 다시 안 알림(12-08 #503 18:38·18:40 두 번)
            if "⛔" in rx.pattern and (i or "⛔" in (doing(brief(split(text)[1])) or "")):
                continue
            # 정정은 따옴표·백틱 안 말을 안 본다 — 규칙을 설명하며 "정정('틀렸습니다')" 라고 쓴 걸 정정으로 잡았다(12-08 #478)
            if m := rx.search(QUOTED.sub("", t) if "정정" in rx.pattern else t):
                line = next((x for x in t.split("\n") if m.group(0) in x), t)
                issue(f.parent.name if d is not None else a.task, why, line)
    # 특정 낱말('ㄱ') 요구는 리포트 뒤 글에서 바꿔 쓴다 — 옛 규칙을 실은 세션이 쓰고 다른 세션이 그대로 옮겼다(12-08 #477→#483 캡처)
    unk = lambda t: t and re.sub(r"['\"‘“]ㄱ+['\"’”]\s*(?:을|를|으로|로|라고)?\s*(?=보내|쓰|써|입력|눌|올)", "아무 말이나 ", re.sub(
        r"메모에\s*['\"‘“]?ㄱ+['\"’”]?\s*(?:라고\s*)?(?:쓰고|써서|써)?", "메모에 한마디 쓰고", t))
    a.now, a.ask, a.memo, a.report = map(unk, (a.now, a.ask, a.memo, a.report))
    a.answer = [[q, unk(t)] for q, t in a.answer]
    for t in [a.ask, a.memo, a.report, *(x[1] for x in a.answer), *("```a2ui\n" + re.sub(r"^\s*```a2ui[ \t]*\n|\n?```\s*$", "", x[1]) + "\n```" for x in a.ui)]:
        for msg in a2ui_check(t or ""):
            print(f"알림: 화면(a2ui) — {msg}. 화면엔 그 자리에 오류가 뜬다(board 스킬 '세션이 짜는 화면')", file=sys.stderr)
    if d is not None and unread(d):   # 일하는 중에 사용자가 또 보냄 — 보드가 쉴 때까지 들고 있다(12-08 #478: 그 말 뒤에 엉뚱한 ⇒ 가 붙었다)
        try:   # 그 말을 보여 준다 — 세션이 10분 일하는 동안 5개가 묶여 "대답도전혀없네"(12-08 #478). 정식 배달(승인)은 그대로 턴 끝
            pend = json.loads((d / ".sent").read_text(encoding="utf-8")).get("said", [])
        except (OSError, ValueError):
            pend = []
        said = " / ".join(f"{k}: {t.strip().splitlines()[0][:80]}" for k, t in pend[-5:] if t.strip())
        print("알림: 아직 안 받은 [보내기]가 있다(턴을 끝내면 정식으로 들어온다)"
              + (f" — {said}. 일이 길면 지금 --memo·--answer 로 '받음 — 무엇을 끝내고 답함' 부터" if said else "")
              + ". 지금 쓰는 ⇒ 가 그 말의 답처럼 읽히지 않게 확인", file=sys.stderr)
    try:
        if a.now:
            # 12-07 #474 사용자 "왜 항상 ㄱ 라고 쓰라고 하는지" — 옛 규칙을 실은 채 떠 있는 세션이 아직 'ㄱ' 를 요구한다. 답은 아무 말이나 된다.
            now = re.sub(r"메모에\s*['\"‘“]?ㄱ+['\"’”]?\s*(?:라고\s*)?(?:쓰고|써서|써)", "메모에 한마디 쓰고", a.now)
            text = set_now(text, fix_where(now, "요약", o)); did.append("지금")
        if a.ask:
            if not ITEM.match(a.ask.lstrip().split("\n")[0]):
                sys.exit("--ask 는 '### [ ] Q2. 질문 한 줄' 로 시작해야 합니다")
            first = a.ask.lstrip().split("\n")[0]
            m = ITEM.match(first)
            have, ask, qid = {x.group(2) for x in map(ITEM.match, text.split("\n")) if x}, a.ask, m.group(2)
            if qid in have:   # 12-07: Q2 가 둘이라 화면 답이 앞 Q2 에 붙었다 — 겹치면 다음 번호로 단다
                qid = qid_next(have)
                ask = a.ask.replace(first, first[:m.start(2)] + qid + first[m.end(2):], 1)
                did.append(f"{m.group(2)} 가 이미 있어")
            text = add_to_sec(text, "정할 것", fix_where(ask, "정할 것", o).strip("\n").split("\n"), top=False)
            q = next(b for b in parse(split(text)[1]) if b["type"] == "item" and b["id"] == qid)
            did.append(f"새 질문 {qid}({shape(q) or '글로만 답'})")
            if not q["choices"] and not q["fields"] and not A2UI_BLOCK.search(q["desc"]):
                print(f"알림: {qid} 는 단추·칸이 없어 사용자가 글로 답해야 합니다 — 고를 게 있으면 설명 첫 줄을 `A 이름(추천) · B 이름`,"
                      " 여러 개면 `(여러 개)` 를 붙이고, 값을 받으려면 `✎ 이름: 기본값` 줄(board 스킬 '질문 부품')", file=sys.stderr)
        for qid, ans in a.answer:
            wordy(ans, qid + " 답")
            text = append_lines(text, qid, say_lines(fix_where(ans, "정할 것", o))); did.append(qid + " 답")
        for qid, src in a.ui:
            try:
                text = ui_replace(text, qid, src); did.append(qid + " 화면 바꿈")
                ls = text.split("\n"); s0, e0 = (_item_range(ls, qid) if qid != MEMO else (0, len(ls)))
                tail = next((x.strip() for x in reversed(ls[s0:e0]) if x.strip()), "")
                if qid not in {x[0] for x in a.answer} and tail != UI_DONE:   # 차례를 사용자에게(연달아 바꾸면 한 줄만) — 이 줄이 없으면 그 질문은 계속 '세션 차례'·'보냄' 표시
                    text = append_lines(text, qid, ["", UI_DONE])
            except ValueError as e:
                sys.exit(str(e))
        for qid in a.decide:
            lines = text.split("\n")
            i, _ = _item_range(lines, qid)
            lines[i] = re.sub(r"^(###\s*\[)[ ~vV]\]", r"\1v]", lines[i])
            text = "\n".join(lines); did.append(qid + " [v]")
    except StopIteration:
        sys.exit("그런 질문이 없습니다 — 질문 id(Q1 …)를 확인")
    if a.memo:
        wordy(a.memo, "메모 답")
        text = append_lines(text, MEMO, say_lines(fix_where(a.memo, MEMO, o))); did.append("메모 답")
    if a.report:
        wordy(a.report, "보고")
        r = fix_where(a.report, "알려 드릴 것", o).strip("\n")
        r = r if r.startswith("- ") else f"- {datetime.datetime.now():%H:%M} " + r
        text = add_to_sec(text, "알려 드릴 것", r.split("\n"), top=True); did.append("보고")
    if a.pr or a.unpr:
        try:
            keys, gone = [pr_key(x) for x in a.pr], [pr_key(x) for x in a.unpr]
        except ValueError as e:
            sys.exit(str(e))
        if keys:
            pr_bind(d, keys)
        if gone:
            pr_unbind(d, gone)
        did.append("PR " + (" ".join(prs(d)) or "없음"))
    if a.done and (nums := not_done(d)):
        rest = re.sub(r"^\s*(지금:\s*)?끝\s*[—-]*\s*", "", a.now or "")
        text = set_now(text, f"PR {nums} 머지 기다림" + (f" — {rest}" if rest else "")); did.append(f"끝 안 함 — PR {nums} 열림")
        print(f"끝 안 함: PR {nums} 이 아직 열려 있다 — 머지·닫힘을 보드가 이 세션에 알린다. 그때 정리하고 닫는다(상관없는 PR 이면 --unpr).", file=sys.stderr)
    elif a.done:
        text = close_now(set_meta(text, "status", "끝"), f.parent.name); did.append("끝")
    elif a.ask and split(text)[0].get("status", "") in DONE:   # 끝난 작업에 새 질문 — 그대로면 '끝난 작업' 목록에 묻혀 안 보인다
        text = set_meta(text, "status", "진행 중"); did.append("다시 엶")
    if not did:
        sys.exit("고칠 것이 없습니다 — --now·--report·--memo·--answer·--decide·--ask·--done 중 하나 이상")
    write(f, text)
    claim(f)
    print(f"#{no_of(a.task)} {a.task}: " + " · ".join(did))


def cmd_orphans(a):
    """보냈는데 듣는 세션이 없어 안 읽힌 작업 — 아무 세션이나 이걸 보고 그 세션에 SendMessage 로 깨워 준다."""
    found = 0
    for t in all_ids():
        s = summary(t)
        if s.get("unread") and not s.get("listening"):
            found += 1
            print(f"{t}\t{s['session']}\t{s['title'][:60]}")
            print(f"  SendMessage → {s['session']}: Task Board {t} 에 사용자가 [보내기] 했는데 이 세션의 board wait 가 꺼져 있어 못 깼습니다."
                  f" `board wait {t}` 를 Bash run_in_background 로 다시 걸어 주세요 — 바로 끝나며 보낸 내용을 보여 줍니다.")
    if not found:
        print("안 읽힌 작업 없음")


def cmd_setup(a):
    """처음 한 번(여러 번 해도 같음) — 설정 파일 · board 명령 링크 · PC 화면(리눅스 systemd 사용자 서비스) · 채널 MCP 등록.
    플러그인으로 깔았으면 세션 시작 훅이 이걸 안내한다. 이 PC 처럼 install.sh 로 깔면 install.sh 가 부른다."""
    here = pathlib.Path(__file__).resolve().parent
    cfgf = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "board" / "env"
    if not cfgf.is_file():
        cfgf.parent.mkdir(parents=True, exist_ok=True)
        write(cfgf, f"BOARD_DIR={HOME / 'board'}\nBOARD_PORT=8770\n"
                    "# 밖(폰)에서 보기 — 슬랙 코드 로그인 · 🔔 끝 알림. 둘 다 있으면 127.0.0.1:BOARD_PUBLIC_PORT 에 밖의 문이 열린다(터널을 붙인다)\n"
                    "# SLACK_BOT_TOKEN=\n# BOARD_SLACK_EMAIL=\n# BOARD_PUBLIC_URL=https://board.example.com\n")
        cfgf.chmod(0o600)
        print(f"설정 만듦: {cfgf}")
    bindir = pathlib.Path(os.environ.get("XDG_BIN_HOME") or HOME / ".local" / "bin")
    bindir.mkdir(parents=True, exist_ok=True)
    (here / "board.py").chmod(0o755)
    link = bindir / "board"
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(here / "board.py")
    print(f"명령: {link} → {here / 'board.py'}" + ("" if shutil.which("board") else f"  (⚠ {bindir} 가 PATH 에 없음)"))
    if sys.platform.startswith("linux") and shutil.which("systemctl") and not a.no_server:
        unit = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "systemd" / "user" / "board.service"
        unit.parent.mkdir(parents=True, exist_ok=True)
        write(unit, f"[Unit]\nDescription=board (Task Board)\n\n[Service]\nExecStart=/usr/bin/env python3 {here / 'board.py'} serve\nRestart=on-failure\n\n[Install]\nWantedBy=default.target\n")
        for cmd in (["daemon-reload"], ["enable", "board.service"], ["restart", "board.service"]):
            subprocess.run(["systemctl", "--user", *cmd], check=False, capture_output=True)
        print(f"PC 화면: http://localhost:{PORT}  (사용자 서비스 board)")
    elif not a.no_server:
        print(f"PC 화면은 수동 — `python3 {here / 'board.py'} serve` ")
    if shutil.which("claude") and sys.platform.startswith("linux"):   # 채널은 /proc 로 세션을 찾는다 — 리눅스만
        spec = {"type": "http", "url": f"http://127.0.0.1:{PORT}/mcp", "headersHelper": f"{link} channel-headers"}
        subprocess.run(["claude", "mcp", "remove", CHAN, "-s", "user"], capture_output=True)
        r = subprocess.run(["claude", "mcp", "add-json", CHAN, json.dumps(spec), "-s", "user"], capture_output=True, text=True)
        print(f"채널 MCP '{CHAN}' 등록" + (" 함" if r.returncode == 0 else f" 실패: {(r.stderr or r.stdout).strip()[:200]}"))
        print(f"  세션을 `claude --dangerously-load-development-channels server:{CHAN}` 로 띄우면 [보내기]가 바로 들어온다(board wait 불필요).")
        print(f"  매번 붙이기 싫으면 래퍼를 PATH 맨 앞에(대화형 실행에만 붙인다, -p·하위 명령은 그대로) — ~/.bashrc 와 ~/.profile 끝에:\n"
              f'    [ -x "{here / "bin" / "claude"}" ] && PATH="{here / "bin"}:$PATH"')


def cmd_channel_headers(a):
    """Claude Code 가 board MCP 에 붙을 때 부른다(headersHelper) — 이 세션의 Claude pid 를 머리글로 알린다."""
    print(json.dumps({"X-Board-Pid": str(claude_pid() or 0)}))


BANNER_TEMPLATE = {
    "emoji": "", "colors": [], "heads": [], "confetti": [], "css": "",
    "_도움말": ("있는 칸만 기본 모양을 덮는다. emoji = 메달 가운데 이모지 하나 · colors = 색 셋 [주, 보조, 밝은 강조] (#rrggbb) · "
              "heads = 머리말 후보(뜰 때마다 하나 고름, 짧게) · confetti = 색종이로 터질 이모지들 · "
              "css = 덧붙일 CSS(창은 640×230 고정, 뼈대: .wrap > .ring + .card > .badge(.halo .emo) .txt(.top(.chip .at) .head .title .now .stamp) .bar canvas#fx, "
              "색 변수 --a --b --c). 이 칸(_도움말)은 지워도 된다."),
}


def cmd_banner(a):
    """이 세션의 '끝' 배너 설정 파일을 만들고(없으면 틀로) 경로를 찍는다. --shot 이면 실제 창과 같은 엔진으로 PNG 두 장(터질 때·가라앉은 뒤)."""
    session = a.session
    if not session:
        pid = claude_pid()
        session = (claude_session(pid) or {}).get("name", "") if pid else ""
    if not short_name(session):
        sys.exit("세션 이름을 모릅니다 — --session \"이름\" 으로")
    f = banner_file(session)
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        write(f, json.dumps(BANNER_TEMPLATE, ensure_ascii=False, indent=2) + "\n")
    print(f"배너 설정: {f}  (세션 '{short_name(session)}')")
    if not a.shot:
        return print("고친 뒤 `board banner --shot` 으로 모양을 본다(화면에 안 띄움).")
    here = pathlib.Path(__file__).resolve().parent
    data = {"title": "MuJoCo 4.0 올리기(#1323) — 전체 점검 통과, 머지 승인 받음", "session": session, "now": "끝 — develop 머지 확인, 브랜치 정리",
            "at": datetime.datetime.now().strftime("%H:%M"), "theme": banner_theme(session)}
    for ms, tag in ((1300, "burst"), (3200, "rest")):
        out = f.with_name(f.stem + f"-{tag}.png")
        r = subprocess.run([sys.executable, str(here / "popup.py"), json.dumps(data, ensure_ascii=False), "--shot", str(out), str(ms)],
                           capture_output=True, text=True, timeout=60)
        print(f"{tag}: {out}" if out.is_file() and r.returncode == 0 else f"{tag}: 실패 {r.stderr.strip()[-200:]}")


def cmd_list(a):
    """기본은 진행 중만 — 끝난 작업이 쌓이면(12-07 439개, 75 KB) 한 번 부를 때마다 세션 맥락을 먹는다."""
    rows = [summary(t) for t in all_ids()]
    hid = 0 if a.all else sum(s["status"] == "끝" for s in rows)
    for s in sorted((s for s in rows if a.all or s["status"] != "끝"), key=lambda s: (s["status"] == "끝", -s["mine"], -s["mtime"])):
        when = datetime.datetime.fromtimestamp(s["mtime"]).strftime("%m-%d %H:%M")
        print(f"{s['status']:4}  내차례 {s['mine']:<2} {when}  {'#%s' % s['no'] if s.get('no') else '':>5} {s['id']:<34} {s['title'][:40]}  [{s['session']}]")
    if hid:
        print(f"(끝난 작업 {hid}개는 숨김 — board list --all)")


def main(argv=None):
    p = argparse.ArgumentParser(prog="board", description="Task Board — 세션들이 사용자에게 물을 것을 작업별 탭으로")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    n = sub.add_parser("new")
    n.add_argument("task")
    n.add_argument("--title", required=True)
    n.add_argument("--session", required=True, help="ListAgents 맨 위의 이 세션 이름 [ref]")
    n.add_argument("--summary", default="")
    w = sub.add_parser("wait")
    w.add_argument("task", nargs="+")
    w.add_argument("--max", type=float, default=110, help="분 — 백그라운드 작업 상한(2시간) 안으로")
    w.add_argument("--poll", type=float, default=2)
    sub.add_parser("done").add_argument("task")
    sy = sub.add_parser("say", help="문서 고치기를 한 번에 — 지금 줄·보고·메모/질문 답·[v]·새 질문·끝")
    sy.add_argument("task")
    sy.add_argument("--now", default="", help="요약 `지금:` 줄")
    sy.add_argument("--report", default="", help="'알려 드릴 것' 맨 위에(- 로 시작 안 하면 '- HH:MM ' 을 붙임)")
    sy.add_argument("--memo", default="", help="메모 칸 끝(사용자 마지막 메모 아래)에 ⇒ 답")
    sy.add_argument("--answer", nargs=2, action="append", default=[], metavar=("Q", "TEXT"), help="그 질문 끝에 ⇒ 답")
    sy.add_argument("--decide", action="append", default=[], metavar="Q", help="그 질문을 [v] 로")
    sy.add_argument("--plain", action="store_true", help="긴 글 검사(wall)를 건너뜀 — 경로·이름 목록처럼 정말 글이어야 할 때만")
    sy.add_argument("--ui", nargs=2, action="append", default=[], metavar=("Q", "A2UI"), help="그 질문(메모) 안 a2ui 화면을 새 것으로 — 단추 누름에 같은 자리로 답")
    sy.add_argument("--ask", action="append", default=[], help="'정할 것' 끝에 새 질문 덩어리('### [ ] Q2. …' 로 시작) — 여러 번 주면 하나씩")
    sy.add_argument("--done", action="store_true", help="끝으로 표시(board done 과 같음)")
    sy.add_argument("--pr", action="append", default=[], help="이 작업에 PR 묶기(번호·owner/repo#N·주소) — 보드가 상태를 지켜본다")
    sy.add_argument("--unpr", action="append", default=[], help="PR 풀기")
    sub.add_parser("list").add_argument("--all", action="store_true", help="끝난 작업까지")
    sub.add_parser("pr-hook", help="(Claude Code 훅이 부름) PR 만들기 뒤 PR 을 이 세션 작업에 묶기")
    sub.add_parser("orphans", help="보냈는데 듣는 세션이 없어 안 읽힌 작업과 깨울 메시지")
    su = sub.add_parser("setup", help="처음 설정 — 설정 파일·명령 링크·PC 화면·채널 MCP(여러 번 해도 같음)")
    su.add_argument("--no-server", action="store_true", help="PC 화면(서버)은 안 켬")
    sub.add_parser("url").add_argument("task", nargs="?", default="")
    bn = sub.add_parser("banner", help="이 세션의 '끝' 배너 꾸미기 — 설정 파일 경로·틀, --shot 이면 PNG 미리보기")
    bn.add_argument("--shot", action="store_true", help="화면에 안 띄우고 PNG 두 장(터질 때·가라앉은 뒤)")
    bn.add_argument("--session", default="", help="세션 이름(기본: 이 명령을 부른 Claude 세션)")
    sub.add_parser("channel-headers", help="(Claude Code 가 부름) board MCP 에 붙을 때 세션 pid 머리글")
    rm = sub.add_parser("remote", help="다른 PC 세션의 문 — add <이름> --out <파일> · rm <이름>")
    rm.add_argument("op", choices=["add", "rm"])
    rm.add_argument("name")
    rm.add_argument("--out", default="")
    a = p.parse_args(argv)
    try:   # 작업 이름 자리에 번호(327·#327)도 받는다
        if a.cmd in ("done", "url", "say") and a.task:
            a.task = tid_of(a.task)
        elif a.cmd == "wait":
            a.task = [tid_of(t) for t in a.task]
    except KeyError as e:
        sys.exit(f"없는 작업 번호: {e} — board list 로 확인")
    if a.cmd == "serve":
        return serve()
    if a.cmd == "url":
        return print(url(a.task))
    if a.cmd == "say":   # --ask 여럿은 하나씩 — 한 칸이던 때 두 번째가 첫 것을 말없이 덮었다(12-08 #399 Q20 사라짐)
        asks, a.ask = a.ask, (a.ask or [""])[0]
        cmd_say(a)
        for q in asks[1:]:
            main(["say", a.task, "--ask", q] + (["--plain"] if a.plain else []) + (["--done"] if a.done else []))   # --done 과 같이 왔으면 다시 열지 않게
        return
    try:
        return {"new": cmd_new, "wait": cmd_wait, "done": cmd_done, "say": cmd_say, "list": cmd_list, "orphans": cmd_orphans,
                "setup": cmd_setup, "banner": cmd_banner, "channel-headers": cmd_channel_headers, "remote": cmd_remote, "pr-hook": cmd_pr_hook}[a.cmd](a)
    except KeyError as e:
        sys.exit(f"없는 작업: {e} — board list 로 확인")


if __name__ == "__main__":
    sys.exit(main())
