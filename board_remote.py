#!/usr/bin/env python3
"""board(다른 PC 용) — Task Board 가 도는 PC 의 '다른 PC 문'으로 보낸다. 그 PC 에서 `board remote add <이름> --out <파일>` 로 만든
토큰 파일을 이 PC 의 ~/.config/board/remote.env 로 옮기고, 이 파일을 PATH 에 `board` 로 둔다(파이썬 표준 라이브러리만).

문서 원본은 보드 PC 에 있다. 여기선 받아(pull) 고치고 올린다(put) — 사본은 BOARD_DIR(기본 ~/board)/<작업>/task.md.

  board new <작업> --title T --session S [--summary S]   문서 만들기(머리 remote: <이름>) + 받아 두기
  board pull <작업>                                      최신을 받아 사본에(붙은 그림 img/ 도)
  board put <작업>                                       사본을 올림 — 그사이 사용자가 썼으면 거절(다시 pull 해서 고친다)
  board done <작업>                                      끝으로 표시
  board list                                             이 PC 이름의 작업
  board channel-headers                                  (Claude Code 가 부름) 채널 MCP 머리글 — 토큰 + 이 세션 id·이름

채널: `claude mcp add-json board '{"type":"http","url":"<BOARD_REMOTE_URL>/mcp","headersHelper":"board channel-headers"}' -s user`
그리고 세션을 `claude --dangerously-load-development-channels server:board` 로 띄우면 [보내기]가 바로 들어온다.
"""
import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

HOME = pathlib.Path.home()
CONF = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "board" / "remote.env"


def config():
    vals = {}
    if CONF.is_file():
        for ln in CONF.read_text(encoding="utf-8").splitlines():
            k, sep, v = ln.partition("=")
            if sep and not k.strip().startswith("#"):
                vals[k.strip()] = v.strip()
    vals.update({k: v for k, v in os.environ.items() if k.startswith("BOARD_")})
    return vals


CFG = config()
LOCAL = pathlib.Path(CFG.get("BOARD_DIR") or HOME / "board").expanduser()


def session():
    """이 명령을 부른 Claude 세션 (id, 이름) — 부모를 ps 로 거슬러 <설정>/sessions/<pid>.json 을 찾는다(/proc 없는 맥도)."""
    sd = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or HOME / ".claude") / "sessions"
    pid = os.getppid()
    for _ in range(10):
        try:
            s = json.loads((sd / f"{pid}.json").read_text(encoding="utf-8"))
            return s.get("sessionId", ""), s.get("name", "")
        except (OSError, ValueError):
            pass
        out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        if not out.isdigit() or int(out) <= 1:
            break
        pid = int(out)
    return os.environ.get("CLAUDE_CODE_SESSION_ID", ""), ""


def api(path, body=None, raw=False):
    if not CFG.get("BOARD_REMOTE_URL") or not CFG.get("BOARD_REMOTE_TOKEN"):
        sys.exit(f"설정이 없습니다: {CONF} (BOARD_REMOTE_URL·BOARD_REMOTE_TOKEN)")
    req = urllib.request.Request(CFG["BOARD_REMOTE_URL"].rstrip("/") + path,
                                 data=None if body is None else json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Authorization": "Bearer " + CFG["BOARD_REMOTE_TOKEN"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", "")
        except ValueError:
            msg = ""
        sys.exit(f"보드가 거절({e.code}): {msg or e.reason}")
    except OSError as e:
        sys.exit(f"보드에 못 닿음({CFG['BOARD_REMOTE_URL']}): {e} — 보드 PC 에서 이 PC 로 오는 터널이 끊겼을 수 있다")
    return data if raw else json.loads(data)


def q(tid):
    return urllib.parse.quote(tid)


def paths(tid):
    d = LOCAL / tid
    return d, d / "task.md", d / ".mtime"


def pull(tid, quiet=False):
    d, f, m = paths(tid)
    r = api(f"/remote/raw?id={q(tid)}")
    d.mkdir(parents=True, exist_ok=True)
    f.write_text(r["text"], encoding="utf-8")
    m.write_text(repr(r["mtime"]), encoding="utf-8")
    for rel in set(re.findall(r"!\[[^\]]*\]\((img/[^)\s/]+)\)", r["text"])):
        if not (d / rel).exists():
            (d / "img").mkdir(exist_ok=True)
            (d / rel).write_bytes(api(f"/remote/file?id={q(tid)}&path={q(rel)}", raw=True))
    if not quiet:
        print(f)


def view(tid):
    base = CFG.get("BOARD_VIEW_URL", "").rstrip("/")
    return f"{base}/#{q(tid)}" if base else ""


def cmd_new(a):
    sid, _ = session()
    r = api("/remote/new", {"id": a.task, "title": a.title, "session": a.session, "summary": a.summary, "sid": sid})
    pull(a.task, quiet=True)
    print(f"{paths(a.task)[1]}\n{view(a.task) or r.get('url', '')}\n고친 뒤엔 board put {a.task} — 사용자 화면엔 올린 것만 보인다.")


def cmd_put(a):
    _, f, m = paths(a.task)
    if not f.is_file() or not m.is_file():
        sys.exit(f"사본이 없습니다 — board pull {a.task} 먼저")
    r = api("/remote/raw", {"id": a.task, "text": f.read_text(encoding="utf-8"), "mtime": float(m.read_text()), "sid": session()[0]})
    m.write_text(repr(r["mtime"]), encoding="utf-8")
    print(f"올림: {a.task}")


def cmd_done(a):
    api("/remote/status", {"id": a.task, "done": True})
    pull(a.task, quiet=True)
    print(f"끝으로 표시: {a.task}")


def cmd_list(a):
    for s in api("/remote/list"):
        print(f"{s['status']:4}  내차례 {s['mine']:<2} {'#%s' % s['no'] if s.get('no') else '':>5} {s['id']:<34} {s['title'][:40]}  {s.get('now') or ''}")


def cmd_headers(a):
    sid, name = session()
    print(json.dumps({"Authorization": "Bearer " + CFG.get("BOARD_REMOTE_TOKEN", ""), "X-Board-Sid": sid, "X-Board-Name": name}))


def main(argv=None):
    p = argparse.ArgumentParser(prog="board", description="Task Board(다른 PC) — 보드 PC 의 다른 PC 문으로")
    sub = p.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new")
    n.add_argument("task")
    n.add_argument("--title", required=True)
    n.add_argument("--session", required=True, help="ListAgents 맨 위의 이 세션 이름 [ref]")
    n.add_argument("--summary", default="")
    for c in ("pull", "put", "done"):
        sub.add_parser(c).add_argument("task")
    sub.add_parser("list")
    sub.add_parser("channel-headers")
    a = p.parse_args(argv)
    {"new": cmd_new, "pull": lambda a: pull(a.task), "put": cmd_put, "done": cmd_done, "list": cmd_list,
     "channel-headers": cmd_headers}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
