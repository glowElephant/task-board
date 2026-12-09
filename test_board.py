"""board.py 문서 해석·고쳐 넣기 자가 점검 — `python3 test_board.py` 가 조용히 끝나면 통과."""
import json

import board
board.PR_REPO = "o/r"   # 번호만 적은 PR 의 저장소(설정 BOARD_PR_REPO)

DOC = """---
title: 시험
session: 세션 [abc123]
status: 진행 중
---
## 요약
한 줄

## 정할 것
### [ ] Q1. 막을까?
A 막는다 · B 그대로

### [ ] Q2. 이미 답한 것
설명
-> 첫 답
⇒ 반영함
   이어지는 줄

### [v] Q3. 끝난 것
-> ㅇㅋ

```bash
# 코드 안 주석은 제목이 아니다
-> 이것도 답이 아니다
```

## 메모
옛 메모
"""


def blocks(text):
    return board.parse(board.split(text)[1])


def items(text):
    return {b["id"]: b for b in blocks(text) if b["type"] == "item"}


it = items(DOC)
assert [*it] == ["Q1", "Q2", "Q3"], it.keys()
assert it["Q1"]["turn"] == "me" and it["Q2"]["turn"] == "me" and it["Q3"]["turn"] == "done"
assert it["Q2"]["entries"] == [{"who": "me", "text": "첫 답"}, {"who": "claude", "text": "반영함\n이어지는 줄"}]
assert "# 코드 안 주석" in it["Q3"]["desc"] and len(it["Q3"]["entries"]) == 1   # 펜스 안은 그대로
_ack = "---\ntitle: t\n---\n## 정할 것\n### [ ] Q1. 올릴까?\nA 올림 · B 보류\n\n-> A\n\n⇒ 받음 — 정식 배달 받는 대로 올림\n\n### [ ] Q2. 할까?\n⇒ 받음 — 먼저 물음\n"
_ai = items(_ack)   # 12-09 #519: 단추로 고른 뒤 세션 '받음' 중간 답 — 차례는 세션 그대로, 배달 글엔 고른 'A'
assert _ai["Q1"]["turn"] == "claude" and board.tail_me(_ai["Q1"]) == "A" and _ai["Q2"]["turn"] == "me", _ai
assert items(_ack.replace("올림\n\n###", "올림\n\n⇒ 올렸습니다 — PR #1\n\n###"))["Q1"]["turn"] == "me"

# 덧붙이기: 질문 끝·메모 끝에 쌓이고, 세션 말 뒤면 새 말이 된다
d = board.add_answer(DOC, "Q2", "또 하나")
assert [e["who"] for e in items(d)["Q2"]["entries"]] == ["me", "claude", "me"] and "### [v] Q3." in d
memo = [b for b in blocks(board.add_answer(DOC, board.MEMO, "질문\n![](img/a.png)")) if b["type"] == "memo"][0]
assert memo["desc"] == "옛 메모" and memo["entries"] == [{"who": "me", "text": "질문\n![](img/a.png)"}]
assert "## 메모\n-> 새 메모" in board.add_answer("본문만", board.MEMO, "새 메모")
_x = board.add_answer(board.add_answer("---\ntitle: x\n---\n## 메모\n-> 첫\n\n⇒ 답", board.MEMO, "둘째"), board.MEMO, "셋째")   # 연달아 보낸 말은 말풍선 따로, 배달은 둘 다(12-08 #483)
_m = next(b for b in board.parse(board.split(_x)[1]) if b["type"] == "memo")
assert [e["text"] for e in _m["entries"]] == ["첫", "답", "둘째", "셋째"] and board.tail_me(_m) == "둘째\n셋째", _m
assert board.add_answer(DOC, "Q1", "  ") == DOC

assert board.split(board.set_meta(DOC, "status", "끝"))[0]["status"] == "끝"
import tempfile, pathlib as _p
assert board.is_local({"local": "yes"}) and not board.is_local({})

# 채널 배달 대상: sid 가 먼저, 없으면 이름이 하나뿐일 때만(같은 이름이 여럿이면 안 보낸다)
import time as _t
live = [("m1", 11, {"sessionId": "s1", "name": "가"}), ("m2", 12, {"sessionId": "s2", "name": "나"})]
board._cinfo.update(at=_t.time() + 1e9, v=(live, {"가": 1, "나": 2}))
assert board.chan_targets({"sid": "s2", "session": "가"}) == ["m2"]
assert board.chan_targets({"session": "가 [abc123]"}) == ["m1"]
assert board.chan_targets({"session": "나"}) == []
assert board.chan_targets({"sid": "없는세션", "session": "다"}) == []

# deliver: [보내기]는 한 번만 넣고 읽음 처리
import queue as _q
board.BOARD, board.EXTRA = _p.Path(tempfile.mkdtemp()), []
(board.BOARD / "t").mkdir()
(board.BOARD / "t" / "task.md").write_text("---\ntitle: 시험 작업\nsession: 가\nsid: s1\n---\n## 정할 것\n### [ ] Q1. 할까?\n-> 응\n")
board.send(board.BOARD / "t", ["Q1"])
q = _q.Queue()
board._chans["m1"] = {"pid": 11, "q": q}
board.deliver()
board.deliver()
assert q.qsize() == 1 and "-> 응" in q.get()["params"]["content"] and not board.unread(board.BOARD / "t")
# 세션이 일하는 중(busy·waiting)이면 들고 있다가 쉬는(idle·shell) 순간 넣는다 — 차례 도중에 넣으면 'NOT from your user' 가 붙는다(12-07 #457)
_cs, _st = board.claude_session, {"status": "busy"}
board.claude_session = lambda pid: dict(_st)
import os as _os; _os.utime(board.BOARD / "t" / ".seen", (1, 1))   # 바로 앞 읽음과 같은 시각 틱에 보내면 새 말로 안 잡힌다(시험에서만)
board.send(board.BOARD / "t", ["Q1"])
for s in ("busy", "waiting"):
    _st["status"] = s; board.deliver()
    assert board.unread(board.BOARD / "t") and board.summary("t")["held"], s
assert q.qsize() == 1 and "미리 알림" in q.get()["params"]["content"]   # 일하는 중엔 미리 알림만 한 번(12-08)
_st.update(status="shell", statusUpdatedAt=_t.time() * 1000); board.deliver()   # 넣기 바로 전에 바뀐 상태
assert q.qsize() == 1 and not board.unread(board.BOARD / "t") and not board.summary("t")["held"]
q.get()
# 넣은 뒤 그 세션 상태가 한 번도 안 바뀌었으면(아직 안 집음) 쉬는 중이어도 기다린다 — 같은 회차에 둘을 따로 넣으면 둘째가 첫째 차례에 낀다(12-07 #459)
_os.utime(board.BOARD / "t" / ".seen", (1, 1)); board.send(board.BOARD / "t", ["Q1"])
board.deliver()
assert q.qsize() == 0 and board.unread(board.BOARD / "t") and board.summary("t")["held"]
_st.update(status="idle", statusUpdatedAt=_t.time() * 1000 + 1); board.deliver()
assert q.qsize() == 1 and not board.unread(board.BOARD / "t")
q.get()
# 한 세션에 갈 것이 여럿이면 한 덩어리로(작업 이름은 쉼표로)
(board.BOARD / "t2").mkdir()
(board.BOARD / "t2" / "task.md").write_text("---\ntitle: 둘째 작업\nsession: 가\nsid: s1\n---\n## 정할 것\n### [ ] Q1. 이것도?\n-> A\n")
_os.utime(board.BOARD / "t" / ".seen", (1, 1)); board.send(board.BOARD / "t", ["Q1"]); board.send(board.BOARD / "t2", ["Q1"])
_st["statusUpdatedAt"] = _t.time() * 1000 + 1; board.deliver()
_m = q.get()["params"]
assert q.qsize() == 0 and set(_m["meta"]["task"].split(",")) == {"t", "t2"} and "-> 응" in _m["content"] and "-> A" in _m["content"], _m
assert not board.unread(board.BOARD / "t") and not board.unread(board.BOARD / "t2")
board.claude_session = _cs
# 받은 시각: 서버 시작 때 처음 보는 옛 문서의 말은 '' (모름), 그 뒤 새로 생긴 말만 문서 수정 시각. 같은 글 두 번도 따로
_sd = _p.Path(tempfile.mkdtemp())
_b = blocks(DOC)
board.stamp(_sd, _b, 0, first=True)
assert [e["at"] for b in _b for e in b.get("entries", ())] == ["", "", ""]
_b = blocks(board.add_answer(board.add_answer(DOC, "Q1", "ㅇㅋ"), "Q3", "ㅇㅋ"))
board.stamp(_sd, _b, _t.mktime((2026, 11, 11, 9, 5, 0, 0, 0, -1)))
_at = {(b["id"], e["text"]): e["at"] for b in _b if b["type"] == "item" for e in b["entries"]}
_q3 = [e["at"] for b in _b if b.get("id") == "Q3" for e in b["entries"]]
assert _q3 == ["", "2026-11-11 09:05"], _q3
assert _at[("Q1", "ㅇㅋ")] == "2026-11-11 09:05" and _at[("Q2", "첫 답")] == ""
_sd2 = _p.Path(tempfile.mkdtemp()); _b = blocks(board.add_answer(DOC, "Q1", "새 작업 말"))
board.stamp(_sd2, _b, _t.mktime((2026, 11, 11, 9, 6, 0, 0, 0, -1)))   # 서버가 떠 있을 때 생긴 문서는 처음부터 시각
assert [e["at"] for b in _b if b.get("id") == "Q1" for e in b["entries"]] == ["2026-11-11 09:06"]
# 밖의 문(터널): 로그인한 기기만, 채널은 로그인해도 403. 이 PC 문은 그대로
import re as _re, argparse as _a
board.LOGINS = _p.Path(tempfile.mkdtemp()) / "logins.json"
def _h(public, cookie="", method="GET", origin=None, host=None):
    h = board.Handler.__new__(board.Handler)
    h.server = type("S", (), {"public": public})()
    h.client_address, h.command, out = ("127.0.0.1", 1), method, []
    h.headers = {"Cookie": cookie, "Host": host or ("board.x" if public else "127.0.0.1:8770"), **({"Origin": origin} if origin else {})}
    h.reply = lambda body, ctype=None, code=200, headers=None: out.append((code, headers or {}))
    return h, out
def _gate(public, path, cookie="", **k):
    h, out = _h(public, cookie, **k)
    return h.gate(path), [c for c, _ in out]
assert _gate(False, "/mcp") == (True, [])
# 이 PC 문: 다른 사이트의 쓰기·다른 이름으로 온 요청(DNS 리바인딩)은 막고, 이 PC 화면·Origin 없는 클라이언트(Claude Code·curl)는 받는다
assert _gate(False, "/api/answer", method="POST", origin="https://evil.example") == (False, [403])
assert _gate(False, "/api/answer", method="POST", origin="null") == (False, [403])
assert _gate(False, "/api/tasks", host="evil.example:8770") == (False, [403])
assert _gate(False, "/api/answer", method="POST", origin="http://localhost:8770", host="localhost:8770") == (True, [])
assert _gate(False, "/mcp", method="POST") == (True, [])
assert _gate(True, "/") == (False, [200])
assert _gate(True, "/api/tasks", "board=nope") == (False, [401])
assert _gate(True, "/mcp") == (False, [403])
# 코드 받기 → 슬랙(가짜) → 코드 → 3달 쿠키 → 들어감. 1분 안 다시 받기·틀린 코드·쓴 코드·로그아웃은 막힘
sent = []
board.slack = lambda text: sent.append(text)
_h(True)[0].login_code(); code = _re.search(r"\d{6}", sent[-1]).group()
_h(True)[0].login_code(); assert len(sent) == 1
h, out = _h(True); h.login(b"code=" + (b"000000" if code != "000000" else b"111111")); assert out[-1][0] == 401
h, out = _h(True); h.login(f"code={code}".encode()); assert out[-1][0] == 303, out
ck = out[-1][1]["Set-Cookie"]; tok = ck.split(";")[0].split("=", 1)[1]
assert "HttpOnly" in ck and "Secure" in ck and "SameSite=Lax" in ck and f"Max-Age={90 * 86400}" in ck
assert tok not in board.LOGINS.read_text() and oct(board.LOGINS.stat().st_mode)[-3:] == "600"
assert _gate(True, "/api/tasks", f"board={tok}") == (True, [])
assert _gate(True, "/mcp", f"board={tok}") == (False, [403])
assert _gate(True, "/api/answer", f"board={tok}", method="POST", origin="https://evil.example") == (False, [403])
assert _gate(True, "/api/answer", f"board={tok}", method="POST", origin="https://board.x") == (True, [])
h, out = _h(True); h.login(f"code={code}".encode()); assert out[-1][0] == 401   # 코드는 한 번만
board._save_logins({}); assert _gate(True, "/api/tasks", f"board={tok}") == (False, [401])   # 모든 기기 로그아웃
# 12-08 #496 점검: http(평문)는 https 로 돌리고 로그인 POST 는 거절, 밖의 문 Origin null 거절, 코드 요청은 IP별 3번, 24시간 틀림 20번이면 전부 막고 10·20번에 슬랙
def _hv(public, scheme, method="GET", ip="1.1.1.1", **k):
    h, out = _h(public, method=method, **k); h.headers = {**h.headers, "Cf-Visitor": '{"scheme":"%s"}' % scheme, "Cf-Connecting-Ip": ip}; h.path = "/api/tasks"
    return h, out
h, out = _hv(True, "http"); assert h.gate("/api/tasks") is False and out[-1][0] == 301 and out[-1][1]["Location"].startswith(("https://", board.PUBLIC_URL or "https://")), out
h, out = _hv(True, "http", method="POST"); assert h.gate("/api/answer") is False and out[-1][0] == 403
h, out = _hv(False, "http"); assert h.plain() is False   # 이 PC 문은 상관없음
assert _gate(True, "/api/answer", f"board={tok}", method="POST", origin="null")[1] in ([401], [403])
board._save_logins({}); _v = board._logins(); _v[board.hashlib.sha256(b"T2").hexdigest()] = _t.time() + 99; board._save_logins(_v)
assert _gate(True, "/api/answer", "board=T2", method="POST", origin="null") == (False, [403])
assert _gate(True, "/api/answer", "board=T2", method="POST", origin="https://board.x") == (True, [])
board._auth.update(sent=[], by_ip={}, wrong=[]); sent.clear()
for i in range(4):
    board._auth["sent"] = [s - 61 for s in board._auth["sent"]]; board._auth["by_ip"] = {k: [s - 61 for s in v] for k, v in board._auth["by_ip"].items()}
    _hv(True, "https", ip="9.9.9.9")[0].login_code()
assert len(sent) == 3, sent   # 넷째는 같은 IP 라 막힘
board._auth["sent"] = [s - 61 for s in board._auth["sent"]]; _hv(True, "https", ip="8.8.8.8")[0].login_code(); assert len(sent) == 4   # 다른 IP 는 됨
sent.clear(); board._fails.clear()
for i in range(25):
    h, out = _hv(True, "https", ip=f"10.0.0.{i}"); h.login(b"code=000001")
assert out[-1][0] == 429 and len(board._auth["wrong"]) == board.DAY_WRONG, (out, len(board._auth["wrong"]))
assert [m for m in sent if "틀린 로그인 코드" in m] and len([m for m in sent if "틀린 로그인 코드" in m]) == 2, sent
h, out = _hv(True, "https", ip="7.7.7.7"); h.login_code(); assert out == [] or out[-1][0] == 429   # 막힌 동안 코드도 안 보냄
board._auth.update(code="", wrong=[], by_ip={}, sent=[]); board._fails.clear()
# 🔔: 진행 중이면 안 보내고, 끝이 되면 한 번 보내고 지운다
(board.BOARD / "t" / ".bell").touch(); sent.clear(); board.ring_done(); assert sent == []
board.cmd_done(_a.Namespace(task="t")); board.ring_done(); board._rang.clear(); board.ring_done()
assert len(sent) == 1 and "시험 작업" in sent[0] and not (board.BOARD / "t" / ".bell").exists(), sent
# 배너: 서버 시작 때는 기록만, 진행 중 → 끝 으로 바뀔 때 한 번(이미 끝이던 작업은 안 띄움)
board.POPUP = True
(board.BOARD / "u").mkdir(); (board.BOARD / "u" / "task.md").write_text("---\ntitle: 배너 작업\nsession: 버그 [abc123]\nstatus: 진행 중\n---\n## 요약\n지금: 고치는 중\n")
board.watch_done(first=True); assert board._pops.empty()
_t.sleep(0.02); board.cmd_done(_a.Namespace(task="u")); board.watch_done(); board.watch_done()
_pop = board._pops.get_nowait(); assert _pop["title"] == "배너 작업" and _pop["session"] == "버그 [abc123]" and board._pops.empty(), _pop
# 새 작업 맡기기: 고른 세션 sid 로 문서, 할 일은 메모에 내 말로, 대기실 사진은 작업 img/ 로, 🔔, 바로 배달(첫 답 전까지 '새 작업' 안내)
board._cinfo.update(at=_t.time() + 1e9, v=([("m1", 11, {"sessionId": "s1", "name": "가"})], {"가": 1}))
(board.BOARD / ".staging" / "img").mkdir(parents=True); (board.BOARD / ".staging" / "img" / "x.png").write_bytes(b"png")
_tid = board.assign("s1", "로그 봐 줘: 어제 밤", "어제 밤 로그 확인\n![](img/x.png)", bell=True)
_m, _b = board.split((board.BOARD / _tid / "task.md").read_text())
assert _tid == "로그-봐-줘-어제-밤" and _m["sid"] == "s1" and _m["session"] == "가" and _m["from"] == "board", (_tid, _m)
assert (board.BOARD / _tid / "img" / "x.png").is_file() and (board.BOARD / _tid / ".bell").exists() and board.unread(board.BOARD / _tid)
_memo = [b for b in board.parse(_b) if b["type"] == "memo"][0]
assert _memo["entries"] == [{"who": "me", "text": "어제 밤 로그 확인\n![](img/x.png)"}]
assert "새 작업" in board.report_text(_tid, board.BOARD / _tid)
# 배달 글: 메모는 그 말 아래 ⇒ 로(11-24 '알려 드릴 것'에 답한 세션들), 이번에 안 보낸 메모라도 답이 없으면 다시 실어 보낸다
assert "board say " in (_rt := board.report_text(_tid, board.BOARD / _tid)) and "메모 답은 --memo(그 메모 아래)" in _rt
_sent = board.BOARD / _tid / ".sent"; _keep = _sent.read_text(); _sent.write_text(json.dumps({"at": "x", "items": ["Q1"]}))
assert "메모(전에 보낸 것 — 아직 ⇒ 답 없음):\n    -> 어제 밤 로그 확인" in board.report_text(_tid, board.BOARD / _tid); _sent.write_text(_keep)
_doc = (board.BOARD / _tid / "task.md").read_text()                       # 'A' 만 온 답엔 고른 선택지, ⛔ 지금 줄도 같이(12-07 #474)
(board.BOARD / _tid / "task.md").write_text(_doc.replace("## 정할 것", "## 정할 것\n### [ ] Q1. 열까?\nA 연다(추천) · B 안 연다\n-> A\n\n### [ ] Q2. 할까?\nA 한다(추천) · B 만다\n-> ㅇㅋ", 1)
                                             .replace("## 요약\n", "## 요약\n지금: ⛔ 막힘: 환경 x 만들기\n", 1))
_rt = board.report_text(_tid, board.BOARD / _tid)
assert "(고른 것 A: 연다(추천))" in _rt and "(고른 것 A: 한다(추천))" in _rt and "지금 줄: ⛔ 막힘: 환경 x 만들기" in _rt, _rt
(board.BOARD / _tid / "task.md").write_text(_doc)
assert board.slug("로그 봐 줘: 어제 밤") == "로그-봐-줘-어제-밤-2"
try:
    board.assign("없는", "제목", "할 일"); raise AssertionError("없는 세션에 맡김")
except KeyError:
    pass
# 멈춤: 진행 중 + 세션 안 일함 + 사용자 차례 질문 없음 → '확인 필요'(mine 1). 일하는 중·기다림·내 차례 질문·끝은 아님
board._live.update(at=_t.time() + 1e9, v={"s1": "idle", "s2": "busy"})
for _n, _sid, _now, _st, _q in [("멈1", "s1", "남은 건 5분 실행(사용자)", "진행 중", "[v]"), ("멈2", "없음", "x", "진행 중", "[v]"),
                                 ("일", "s2", "x", "진행 중", "[v]"), ("기", "s1", "리뷰 기다림", "진행 중", "[v]"),
                                 ("질", "s1", "x", "진행 중", "[ ]"), ("끝", "s1", "x", "끝", "[v]"), ("예", "s1", "03:00 회차 뒤 확인", "진행 중", "[v]")]:
    (board.BOARD / _n).mkdir()
    (board.BOARD / _n / "task.md").write_text(f"---\ntitle: {_n}\nsid: {_sid}\nstatus: {_st}\n---\n## 요약\n지금: {_now}\n\n## 정할 것\n### {_q} Q1. 할까?\n")
_s = {n: board.summary(n) for n in ["멈1", "멈2", "일", "기", "질", "끝", "예"]}
assert [n for n, s in _s.items() if s["stuck"]] == ["멈1", "멈2"] and _s["멈1"]["mine"] == 1 and _s["질"]["mine"] == 1, _s
assert _s["예"]["until"] and not _s["예"]["mine"] and _s["멈1"]["until"] is None, _s["예"]
# 한도 사용량: 같은 창이면 최댓값(쉬던 세션의 옛 값에 안 덮임), 새 창이면 새 값, 지난 창·없는 창(울트라 5시간)·깨진 파일은 빠짐
board.USAGE = _p.Path(tempfile.mkdtemp()); _T = _t.time()
_w = lambda n, d: (board.USAGE / f"{n}.json").write_text(json.dumps(d))
_win = lambda r, p: {"resets_at": _T + r, "used_percentage": p}
_w("old", {"five_hour": _win(1000, 90), "seven_day": _win(9e4, 10)}); _w("busy", {"five_hour": _win(1030, 40), "seven_day": _win(9e4, 30)})
_w("idle", {"five_hour": _win(1000, 20)}); _w("gone", {"seven_day": _win(-5, 99)})
(board.USAGE / "bad.json").write_text("{"); (board.USAGE / "none.json").write_text('{"five_hour": {}}')
_u = board.usage()
assert _u["five_hour"]["used_percentage"] == 90 and _u["seven_day"]["used_percentage"] == 30, _u
_w("new", {"five_hour": _win(9000, 5)}); assert board.usage()["five_hour"]["used_percentage"] == 5
for _f in board.USAGE.glob("*.json"): _f.unlink()
_w("ultra", {"seven_day": _win(9e4, 24)}); _w("stale5", {"five_hour": _win(-60, 70)})
assert list(board.usage()) == ["seven_day"], board.usage()
import os
_w("stale7", {"seven_day": _win(9e4, 86)}); os.utime(board.USAGE / "stale7.json", (_T - 86400, _T - 86400))
assert board.usage()["seven_day"]["used_percentage"] == 24, board.usage()   # 하루 전 세션의 옛 86% 는 지금 24% 를 못 덮는다
# 예약: `지금:` 줄의 아직 안 온 시각 — 날짜 없으면 고친 뒤 처음 오는 그 시각, 다 지났으면 None
import datetime as _dt
_b = _dt.datetime(2026, 11, 17, 14, 0).timestamp(); _at = lambda *a: _dt.datetime(*a).timestamp()
assert board.until("오늘 밤(11-18 새벽 03:00) 회차 · 11-18 07:47 결과 확인", _b, _b) == _at(2026, 11, 18, 3, 0)
assert board.until("03:00 회차", _b, _b) == _at(2026, 11, 18, 3, 0) and board.until("오후 3시 회의", _b, _b) == _at(2026, 11, 17, 15, 0)
assert board.until("11-16 03:00 끝남 · 3시간 걸림", _b, _b) is None and board.until("x", _b, _b) is None
assert board.until("11-18 03:00", _b, _at(2026, 11, 18, 4, 0)) is None   # 지나면 다시 멈춤 판정
assert board.until("01-02 09:00", _at(2026, 12, 30, 9, 0), _at(2026, 12, 30, 9, 0)) == _at(2027, 1, 2, 9, 0)
assert board.until("자동 리포트 켜짐(09:35)", _at(2026, 12, 8, 9, 36), _at(2026, 12, 8, 9, 37)) is None   # 조금 전 시각 = 한 일, 예약 아님(#483)
# 검색: 끝난 작업까지, 본문(답)에서도, 낱말 모두(AND)·대소문자 무시, 숨김(local) 빠짐, 미리보기는 걸린 줄에서 머리표 뗀 것
(board.BOARD / "찾기끝").mkdir(); (board.BOARD / "찾기끝" / "task.md").write_text("---\ntitle: 키 바꾸기\nstatus: 끝\n---\n## 메모\n-> Keystore 비번은 어디?\n")
(board.BOARD / "찾기숨김").mkdir(); (board.BOARD / "찾기숨김" / "task.md").write_text("---\ntitle: 숨김\nstatus: 진행 중\n---\nkeystore 비번\n")
_r = board.search("KEYSTORE 비번", hide=lambda tid: tid == "찾기숨김")
assert [x["id"] for x in _r] == ["찾기끝"] and _r[0]["snippet"] == "Keystore 비번은 어디?", _r
assert board.search("keystore 없는말") == [] and board.search("  ") == []
# 캐싱: 같은 응답이면 304(본문 없음), 문서가 부르는 그림은 수정 시각을 주고 ?v= 가 붙으면 고정 캐시. POST·오류는 저장 금지 그대로
import threading as _th, urllib.request as _ur, urllib.error as _ue
(board.BOARD / "캐시").mkdir(); (board.BOARD / "캐시" / "img").mkdir()
(board.BOARD / "캐시" / "img" / "a.png").write_bytes(b"png"); (board.BOARD / "캐시" / "task.md").write_text("---\ntitle: 캐시\nstatus: 진행 중\n---\n## 메모\n-> ![](img/a.png) ![](img/없음.png) ![](../t/task.md)\n")
_srv = board.http.server.ThreadingHTTPServer(("127.0.0.1", 0), board.Handler); _srv.public = False
_th.Thread(target=_srv.serve_forever, daemon=True).start()
_base = f"http://127.0.0.1:{_srv.server_port}"
def _get(path, **hd):
    try:
        with _ur.urlopen(_ur.Request(_base + path, headers=hd)) as r:
            return r.status, dict(r.headers), r.read()
    except _ue.HTTPError as e:
        return e.code, dict(e.headers), e.read()
_c, _hd, _body = _get("/api/task?id=" + _ur.quote("캐시"))
assert _c == 200 and _hd["Cache-Control"] == "private, no-cache" and _hd["ETag"], _hd
assert list(json.loads(_body)["files"]) == ["img/a.png"], json.loads(_body)["files"]   # 없는 그림·폴더 밖은 빠짐
assert _get("/api/task?id=" + _ur.quote("캐시"), **{"If-None-Match": _hd["ETag"]})[:1] == (304,)
assert _get("/api/task?id=" + _ur.quote("캐시"), **{"If-None-Match": '"other"'})[0] == 200
# 12-08 #496 Q8: 밖의 문은 모든 응답(401·301 포함)에 X-Robots-Tag, /robots.txt 는 로그인 없이 전부 막음. 이 PC 문엔 안 붙음
assert "X-Robots-Tag" not in _get("/api/task?id=" + _ur.quote("캐시"))[1]
_srv.public = True
_c, _hd, _body = _get("/robots.txt", **{"Cf-Visitor": '{"scheme":"https"}'})
assert _c == 200 and _body == b"User-agent: *\nDisallow: /\n" and _hd["Content-Type"].startswith("text/plain") and _hd["X-Robots-Tag"] == "noindex, nofollow, noarchive", (_c, _hd)
assert _get("/api/tasks", **{"Cf-Visitor": '{"scheme":"https"}'})[:2][0] == 401 and _get("/api/tasks", **{"Cf-Visitor": '{"scheme":"https"}'})[1]["X-Robots-Tag"]
_srv.public = False
_c, _hd, _ = _get("/files/" + _ur.quote("캐시") + "/img/a.png?v=1"); assert _c == 200 and "immutable" in _hd["Cache-Control"], _hd
# /files: 스크립트가 돌 수 있는 것(html·svg)은 따로 된 출처, 전부 nosniff, 그림은 격리 안 함. 올리기는 그림·영상만
(board.BOARD / "캐시" / "x.html").write_text("<script>fetch('/api/answer')</script>"); (board.BOARD / "캐시" / "img" / "s.svg").write_text("<svg/>")
_c, _hd, _ = _get("/files/" + _ur.quote("캐시") + "/x.html"); assert _c == 200 and _hd["Content-Security-Policy"].startswith("sandbox allow-scripts") and _hd["X-Content-Type-Options"] == "nosniff", _hd
_c, _hd, _ = _get("/files/" + _ur.quote("캐시") + "/img/s.svg"); assert "sandbox" in _hd["Content-Security-Policy"], _hd
_c, _hd, _ = _get("/files/" + _ur.quote("캐시") + "/img/a.png"); assert "Content-Security-Policy" not in _hd and _hd["X-Content-Type-Options"] == "nosniff", _hd
_c, _hd, _ = _get("/"); assert _hd["Content-Security-Policy"] == "frame-ancestors 'self'", _hd
def _post(path, data):
    try:
        with _ur.urlopen(_ur.Request(_base + path, data=data, method="POST")) as r:
            return r.status, json.loads(r.read())
    except _ue.HTTPError as e:
        return e.code, json.loads(e.read())
assert _post("/api/image?id=" + _ur.quote("캐시") + "&ext=html", b"<script>")[0] == 415
assert _post("/api/image?id=" + _ur.quote("캐시") + "&ext=svg+xml", b"<svg/>")[0] == 415
_c, _r = _post("/api/image?id=" + _ur.quote("캐시") + "&ext=jpeg", b"jpg"); assert _c == 200 and _r["path"].endswith(".jpg"), _r
assert _get("/files/" + _ur.quote("캐시") + "/img/a.png")[1]["Cache-Control"] == "private, no-cache"
assert _get("/api/task?id=" + _ur.quote("없다"))[1]["Cache-Control"] == "no-store"
# 바로 알림(/api/events, 12-08 #478 ④): 문서가 바뀌면 지킴이가 n 을 올리고 열린 연결에 'data: n' 이 곧바로 온다
_th.Thread(target=board.watch_loop, args=(0.05,), daemon=True).start(); board.time.sleep(0.3)
_es = _ur.urlopen(_base + "/api/events", timeout=3)
assert _es.headers["Content-Type"] == "text/event-stream", dict(_es.headers)
board.time.sleep(0.1); _t0 = board.time.time()
(board.BOARD / "캐시" / "task.md").write_text("---\ntitle: 캐시\nstatus: 진행 중\n---\n## 메모\n-> 바뀜\n")
_line = _es.readline(); assert _line.startswith(b"data: ") and board.time.time() - _t0 < 1, (_line, board.time.time() - _t0)
_es.close()
_srv.shutdown()
print("ok")

# 객관식: 세션이 쓰는 두 모양(한 줄 A·B·C / 줄마다 A·B·C)을 단추로, A 부터 차례로 둘 이상일 때만
_c = lambda d: [(c["key"], c["label"], c["rec"]) for c in board.choices(d)]
assert _c('A **올림**(추천) · B 안드로이드 7 은 지켜야 함(그러면 "닿는 길 없음") · C 고칠 것 있음') == [("A", "올림", True), ("B", "안드로이드 7 은 지켜야 함", False), ("C", "고칠 것 있음", False)]
assert _c("**A 일단 그대로 써 보기**(추천). 캐싱이 이미\n**B Tailscale**. PC·노트북·폰에\n  - PC 설치는 sudo\n**C 사내 망에서만 PC 로 바로 붙기**. 노트북") == [("A", "일단 그대로 써 보기", True), ("B", "Tailscale", False), ("C", "사내 망에서만 PC 로 바로 붙기", False)]
assert _c("길이는 **A 3분 30초 안팎**(추천 — 지금) · B 4~5분(더 길게) · C 그대로") == [("A", "3분 30초 안팎", True), ("B", "4~5분", False), ("C", "그대로", False)]
assert _c("A **파일 보내기**: 폰으로\nB **다른 곳에 쓰기**: 보고서\n  - 11/02 재부팅\nD 다른 일(적어 주세요)") == [("A", "파일 보내기", False), ("B", "다른 곳에 쓰기", False)]
assert _c("플랜 A 로 가면 됩니다") == [] and _c("A 하나뿐") == [] and _c("B 먼저 · C 다음") == []
assert [c["key"] for c in board.choices("**A 거부**(추천). 설명\n· B 앱 고침 — 설명\n· C 실행 파일")] == ["A", "B", "C"]
# 세션마다 쓰는 다른 모양도 단추로(12-08 #487 맥 세션 `- A(추천): …`)
assert _c("- A(추천): 먼저 조사 → 되면 올림\n- B: 그대로 두고 플러그인\n- C: 멈춤") == [("A", "먼저 조사 → 되면 올림", True), ("B", "그대로 두고 플러그인", False), ("C", "멈춤", False)]
assert _c("A(추천) — ① 라우터 열기\nB — 그대로") == [("A", "① 라우터 열기", True), ("B", "그대로", False)]
assert _c("A) 빨강\nB) 파랑") == [("A", "빨강", False), ("B", "파랑", False)] and _c("A. 빨강\nB. 파랑")[1][1] == "파랑"
assert _c("설명 Plan A: 이건 문장") == []
print("choices ok")

# 다른 PC 문: 토큰이 맞는 /mcp·/remote/ 만, 자기 문서(remote: <이름>)만, 다른 PC 연결엔 이 PC 문서가 안 간다
import hashlib as _hl
board.REMOTES = _p.Path(tempfile.mkdtemp()) / "remotes.json"
board.REMOTES.write_text(json.dumps({_hl.sha256(b"tok").hexdigest(): {"name": "mac"}}))
def _rh(path, method="GET", token="tok"):
    h, out = _h(False, method=method)
    h.server = type("S", (), {"remote": True})()
    if token:
        h.headers["Authorization"] = "Bearer " + token
    return h, out, h.gate(path)
assert _rh("/mcp")[2] and _rh("/remote/list")[2]
assert not _rh("/mcp", token="")[2] and not _rh("/mcp", token="nope")[2] and not _rh("/api/tasks")[2] and not _rh("/api/answer", "POST")[2]
assert _gate(False, "/remote/list") == (False, [403]) and _gate(True, "/remote/list") == (False, [403])
h, out, _ = _rh("/remote/new", "POST")
h.remote_post("/remote/new", {"id": "mac-x", "title": "맥 일", "session": "mac [9e2629]", "sid": "ms"})
_m = board.split((board.BOARD / "mac-x" / "task.md").read_text())[0]
assert out[-1][0] == 200 and _m["remote"] == "mac" and _m["sid"] == "ms" and _m["session"] == "mac [9e2629]", (out, _m)
_f = board.BOARD / "mac-x" / "task.md"
h.remote_post("/remote/raw", {"id": "mac-x", "text": "---\ntitle: 바꿈\nremote: 남\n---\n본문\n", "mtime": 0}); assert out[-1][0] == 409
h.remote_post("/remote/raw", {"id": "mac-x", "text": "---\ntitle: 바꿈\nremote: 남\n---\n본문\n", "mtime": _f.stat().st_mtime})
assert board.split(_f.read_text())[0]["remote"] == "mac"   # 이름은 못 바꾼다
try:
    h.own("t"); raise AssertionError("남의 문서를 열었다")
except KeyError:
    pass
board._cinfo.update(at=_t.time() + 1e9, v=([("m1", 11, {"sessionId": "s1", "name": "가"}),
                                            ("r1", 0, {"sessionId": "s1", "name": "가", "_remote": "mac"})], {"가": 1}))
assert board.chan_targets({"sid": "s1", "session": "가"}) == ["m1"]                    # 이 PC 문서 → 이 PC 연결만
assert board.chan_targets({"sid": "s1", "session": "가", "remote": "mac"}) == ["r1"]   # 맥 문서 → 맥 연결만
assert board.chan_targets({"session": "가 [abc123]", "remote": "mac"}) == ["r1"] and board.chan_targets({"sid": "s1", "remote": "남"}) == []
print("remote ok")

# 읽음 표시(11-23): 열어 본 뒤 세션이 바꾼 것만 '새' — 목록 한 줄 요약과 블록 표시, 끝난 작업도 읽기 전엔 새
import time as _tm
_rd = board.BOARD / "읽음"; _rd.mkdir()
_rf = _rd / "task.md"
_rf.write_text("---\ntitle: 읽음\nstatus: 진행 중\n---\n## 요약\n지금: 하는 중\n\n## 정할 것\n### [ ] Q1. 할까?\n-> 응\n\n## 알려 드릴 것\n- 옛 소식\n")
assert board.summary("읽음")["news"] == {"labels": ["새 작업"], "now": False}          # 한 번도 안 본 작업
board.mark_read(_rd)
assert board.summary("읽음")["news"] is None
_tm.sleep(0.02)
_rf.write_text(_rf.read_text().replace("지금: 하는 중", "지금: 끝냄").replace("status: 진행 중", "status: 끝")
               .replace("-> 응\n", "-> 응\n⇒ 했습니다\n\n### [ ] Q2. 또?\n").replace("- 옛 소식\n", "- 옛 소식\n- 새 소식\n"))
_n = board.summary("읽음")["news"]
assert _n == {"labels": ["끝남", "지금 줄", "새 질문 Q2", "새 답 1", "본문 1줄"], "now": True}, _n
_dt2 = board.detail("읽음")
_q1 = next(b for b in _dt2["blocks"] if b.get("id") == "Q1")
assert [e.get("new", False) for e in _q1["entries"]] == [False, True] and not _q1["new"]
assert next(b for b in _dt2["blocks"] if b.get("id") == "Q2")["new"]
_al = next(b for b in _dt2["blocks"] if b["type"] == "md" and "새 소식" in b["text"])
assert [_al["text"].split("\n")[i] for i in _al["new"]] == ["- 새 소식"], _al
board.mark_read(_rd)
assert board.summary("읽음")["news"] is None
print("read ok")

# 사용자 말 지키기(11-24 Q1=A): 세션이 지운 `->` 말·칸은 되살리고, 사용자 화면이 지운 자기 말은 받아들인다
_kd = board.BOARD / "지키기"; _kd.mkdir()
_kf = _kd / "task.md"
_kf.write_text("---\ntitle: 지키기\n---\n## 요약\n지금: 하는 중\n\n## 정할 것\n### [ ] Q1. 할까?\n-> 응\n   둘째 줄\n\n"
               "### [ ] Q2. 또?\n-> 나중에\n\n## 알려 드릴 것\n\n## 메모\n-> 메모 하나\n\n-> 메모 둘\n")
board.keep_said(_kd)                                                    # 처음 = 기록만
_orig = board.said_now(_kf.read_text())
_kf.write_text("---\ntitle: 지키기\n---\n## 요약\n지금: 새로 씀\n\n## 정할 것\n### [ ] Q1. 할까?\n⇒ 했습니다\n")   # 세션이 통째로 다시 씀
board.keep_said(_kd)
_t = _kf.read_text()
_s = board.said_now(_t)
assert sorted(w for _, w in _s["words"]) == sorted(w for _, w in _orig["words"]) and _s["secs"] == list(board.SECS), _t
_it = items(_t)
assert [e["who"] for e in _it["Q1"]["entries"]] == ["claude", "claude", "me"] and _it["Q1"]["turn"] == "claude", _t   # 표시는 말 앞 — 차례는 세션
assert "Q2 이 없어져 메모로 옮김" in _t and _t.index("## 알려 드릴 것") < _t.index("## 메모"), _t
board.keep_said(_kd)
assert _kf.read_text() == _t                                            # 되살린 뒤엔 그대로(되풀이 없음)
_kf.write_text(_t.replace("-> 메모 하나\n", ""))                       # 사용자 화면이 지운 것
board.keep_said(_kd, accept=True)
board.keep_said(_kd)
assert "메모 하나" not in _kf.read_text()
_tm.sleep(0.02); board.stamp_all()                                       # 서버 고리(1.5초마다)로도 — 메모 칸째 지운 경우
_kf.write_text(_kf.read_text().split("## 메모")[0])
_tm.sleep(0.02); board.stamp_all()
assert "## 메모" in _kf.read_text() and "메모 둘" in _kf.read_text(), _kf.read_text()
_kd2 = board.BOARD / "지키기2"; _kd2.mkdir()                           # 이어 쓴 말 사이에 세션이 답을 끼워도 되살리지 않는다(11-24 '이슈')
_kf2 = _kd2 / "task.md"
_kf2.write_text("---\ntitle: 지키기2\n---\n## 요약\n지금: x\n\n## 메모\n-> 하나\n-> 둘\n   셋\n")
board.keep_said(_kd2)
_kf2.write_text("---\ntitle: 지키기2\n---\n## 요약\n지금: x\n\n## 메모\n-> 하나\n⇒ 답\n-> 둘\n   셋\n⇒ 답2\n")
board.keep_said(_kd2)
assert "되살렸" not in _kf2.read_text(), _kf2.read_text()
_kf2.write_text("---\ntitle: 지키기2\n---\n## 요약\n지금: x\n\n## 메모\n-> 하나\n⇒ 답\n⇒ 답2\n")   # 줄을 지우면 그 줄만
board.keep_said(_kd2)
_t2 = _kf2.read_text()
assert _t2.count("-> 하나") == 1 and _t2.endswith("⇒ (보드) 세션이 지운 사용자 말을 되살렸습니다\n-> 둘\n-> 셋\n"), repr(_t2)
_s2 = _kd2 / ".said"; _s2.write_text('{"secs": [], "words": [["메모", "하나"]]}')   # 옛 기록(v 없음)은 견주지 않는다
_kf2.write_text("---\ntitle: 지키기2\n---\n## 요약\n지금: x\n\n## 메모\n⇒ 답\n")
board.keep_said(_kd2)
assert "되살렸" not in _kf2.read_text() and '"v": 2' in _s2.read_text()
print("said ok")

# 작업 번호 — 보드 전체 하나, 폴더가 생긴 순, 지운 번호는 다시 안 씀, 이름·번호 둘 다 받음(11-25 'task-번호가-있으면-좋겠는데')
board.BOARD = _p.Path(tempfile.mkdtemp()); board._nums["at"] = 0
for _n in ("먼저", "1502", "나중"):
    (board.BOARD / _n).mkdir(); (board.BOARD / _n / "task.md").write_text(DOC); _tm.sleep(0.01)
_ns = board.numbers()
assert sorted(_ns.values()) == [1, 2, 3] and _ns["먼저"] < _ns["나중"], _ns
assert board.tid_of("#%d" % _ns["나중"]) == "나중" and board.tid_of(str(_ns["먼저"])) == "먼저" and board.tid_of("1502") == "1502"
assert board.summary("나중")["no"] == _ns["나중"] and board.search("#%d" % _ns["먼저"])[0]["id"] == "먼저"
for _f in (board.BOARD / "나중").iterdir():
    _f.unlink()
(board.BOARD / "나중").rmdir(); (board.BOARD / "새것").mkdir(); (board.BOARD / "새것" / "task.md").write_text(DOC)
assert board.no_of("새것") == 4 and board.no_of("먼저") == _ns["먼저"]                 # 지운 3번은 다시 안 씀
try:
    board.tid_of("#99"); raise SystemExit("없는 번호가 통과")
except KeyError:
    pass
print("no ok")

# board say — 명령 한 번에 지금 줄·질문 답·[v]·새 질문·메모 답·보고·끝(Read·Edit 단계를 줄이려고, 11-25)
(board.BOARD / "말하기").mkdir(); (board.BOARD / "말하기" / "task.md").write_text(DOC)
_said_before = [l for l in DOC.split("\n") if l.startswith("->")]
board.main(["say", "말하기", "--now", "고치는 중", "--answer", "Q1", "A 로 갑니다\n둘째 줄", "--decide", "Q1",
            "--ask", "### [ ] Q4. 새로 물을 것\nA · B", "--memo", "받았습니다", "--report", "**끝냈습니다**\n  - 자세히"])
_t = (board.BOARD / "말하기" / "task.md").read_text()
_b = {b.get("id", b["type"]): b for b in blocks(_t) if b["type"] != "md"}
assert "\n## 요약\n지금: 고치는 중\n한 줄\n" in _t, _t
assert _b["Q1"]["status"] == "v" and _b["Q1"]["entries"][-1] == {"who": "claude", "text": "A 로 갑니다\n둘째 줄"}, _b["Q1"]
assert _b["Q4"]["status"] == " " and _b["Q4"]["turn"] == "me", _b["Q4"]
assert _b["memo"]["entries"][-1]["who"] == "claude" and _b["memo"]["entries"][-1]["text"] == "받았습니다"
assert _t.index("## 알려 드릴 것\n- ") < _t.index("## 메모") and "**끝냈습니다**\n  - 자세히\n" in _t     # 없던 칸은 메모 앞에
assert [l for l in _t.split("\n") if l.startswith("->")] == _said_before                              # 사용자 말은 그대로
board.main(["say", "말하기", "--now", "지금: 끝 — 됨", "--report", "- 12:00 둘째 보고", "--done"])
_t = (board.BOARD / "말하기" / "task.md").read_text()
assert board.split(_t)[0]["status"] == "끝" and _t.count("지금:") == 1 and "지금: 끝 — 됨" in _t
assert _t.index("- 12:00 둘째 보고") < _t.index("끝냈습니다")                                          # 새 보고가 맨 위
try:
    board.main(["say", "말하기", "--answer", "Q9", "없음"]); raise AssertionError("없는 질문이 통과")
except SystemExit as e:
    assert "질문이 없습니다" in str(e)
board.main(["say", "말하기", "--ask", "### [ ] Q4. 또 Q4\nA · B", "--done"])   # --done 이 같이 오면 다시 열지 않음                              # 겹친 번호는 다음 번호로(12-07 Q2 두 개)
board.main(["say", "말하기", "--ask", "### [ ] Q40. 첫째\nA 가 · B 나", "--ask", "### [ ] Q41. 둘째\nA 다 · B 라", "--done"])   # --ask 둘 다 들어감(12-08 #399 Q20 사라짐)
assert "Q40. 첫째" in (board.BOARD / "말하기" / "task.md").read_text(encoding="utf-8") and "Q41. 둘째" in (board.BOARD / "말하기" / "task.md").read_text(encoding="utf-8")
_t = (board.BOARD / "말하기" / "task.md").read_text()
assert "### [ ] Q5. 또 Q4" in _t and _t.count("Q4.") == 1, _t
board.main(["say", "말하기", "--memo", "받았습니다(아래 '알려 드릴 것', 아래 Q5)", "--now", "위 '알려 드릴 것' 참고"])   # 칸 위치는 쓰는 칸 기준(12-07 #472)
_t = (board.BOARD / "말하기" / "task.md").read_text()
assert "⇒ 받았습니다(위 '알려 드릴 것', 위 Q5)" in _t and "지금: 아래 '알려 드릴 것' 참고" in _t, _t
assert [e["text"][:5] for e in next(b for b in blocks(_t) if b["type"] == "memo")["entries"][-2:]] == ["받았습니다", "받았습니다"]   # 연달아 한 말은 말풍선 둘(12-08 #483)
board.main(["say", "말하기", "--now", "⛔ 막힘: 환경 x — 메모에 'ㄱ' 쓰고 [보내기]"])                       # 특정 낱말을 요구하지 않는다(12-07 #474)
assert "지금: ⛔ 막힘: 환경 x — 메모에 한마디 쓰고 [보내기]" in (board.BOARD / "말하기" / "task.md").read_text()
print("say ok")

# 겹친 질문 번호 — 세션이 Edit 로 넣어도 서버(stamp_all)가 뒤엣것을 다음 번호로, 사용자 말은 제자리(되살리기로 앞 질문에 붙지 않게)
_d = board.BOARD / "겹침"; _d.mkdir()
_f = _d / "task.md"
_f.write_text("---\ntitle: 겹침\n---\n## 정할 것\n### [v] Q2. 앞 질문\n-> 앞 답\n\n```\n### [ ] Q2. 펜스 안은 질문 아님\n```\n### [ ] Q2. 뒤 질문\n-> A\n")
board.keep_said(_d)
board.stamp_all()
_t = _f.read_text()
assert "### [v] Q2. 앞 질문" in _t and "### [ ] Q3. 뒤 질문" in _t and "### [ ] Q2. 펜스 안은 질문 아님" in _t, _t
board._stamped.pop("겹침", None); board.stamp_all()
assert _f.read_text() == _t and "되살렸" not in _t, _f.read_text()                           # 번호를 바꾼 뒤 사용자 말을 '사라진 말'로 보지 않는다
assert board.fix_dup_ids("### [ ] Q1. a\n### [ ] Q1. b\n### [ ] Q1. c")[0].split("\n") == ["### [ ] Q1. a", "### [ ] Q2. b", "### [ ] Q3. c"]
print("dup ok")

# PR 묶기·지켜보기
assert board.pr_key("1724") == board.pr_key("#1724") == "o/r#1724"
assert board.pr_key("https://github.com/a/b-c/pull/12") == board.pr_key("a/b-c#12") == "a/b-c#12"
try:
    board.pr_key("abc"); raise AssertionError("PR 아닌 값이 통과")
except ValueError:
    pass
_n = lambda **k: {"state": "OPEN", "sha": "s1", "conflict": False, "fail": [], "review": "run", "talk": 0} | k
assert board.pr_events(None, _n()) == []                                                        # 막 올린 PR — 아직 할 일 없음
assert board.pr_events(None, _n(conflict=True, fail=["test"])) == ["충돌 남", "검사 실패: test"]    # 처음 볼 때도 막힌 것은
assert board.pr_events(None, _n(review="ok")) == []                                             # 처음 볼 때 지난 리뷰는 다시 안 알림
assert board.pr_events(_n(), _n(review="ok")) == ["AI 리뷰 나옴: 통과"]                          # 통과여도 알린다(지적을 읽게)
assert board.pr_events(_n(review="ok"), _n(review="ok")) == []
assert board.pr_events(_n(review="ok"), _n(sha="s2", review="fail")) == ["AI 리뷰 나옴: 수정 요청"]
assert board.pr_events(_n(fail=["test"]), _n(fail=["test"])) == []                              # 같은 커밋의 같은 실패는 한 번만
assert board.pr_events(_n(fail=["test"]), _n(sha="s2", fail=["test"])) == ["검사 실패: test"]
assert board.pr_events(_n(), _n(talk=2)) == ["사람 댓글·리뷰 2개 새로"]
assert board.pr_events(_n(), _n(state="MERGED")) == ["머지됨"] and board.pr_events(None, _n(state="MERGED")) == []
assert "사용자가 보낸 말이 아니다" in board.pr_note("겹침", "o/r#9", {"title": "t", "url": "u"}, ["충돌 남"])

board.main(["say", "말하기", "--pr", "1724", "--pr", "a/b#3"])
assert board.prs(board.BOARD / "말하기") == ["o/r#1724", "a/b#3"]
board.main(["say", "겹침", "--pr", "1724"])                                                      # 한 PR 은 한 작업 — 옮겨 묶인다
assert board.prs(board.BOARD / "말하기") == ["a/b#3"] and board.prs(_d) == ["o/r#1724"]
board.main(["say", "말하기", "--unpr", "a/b#3"])
assert board.prs(board.BOARD / "말하기") == []
assert board.summary("겹침")["prs"] == [{"key": "o/r#1724"}]
# 묶인 PR 이 열려 있으면 세션은 못 닫는다 — 지금 줄을 '머지 기다림'으로(12-07 #476 Q1=A)
_gh0, _st = board.gh, {"v": "OPEN"}
board.gh = lambda *x: _st["v"] if x[:2] == ("pr", "view") else None
board.main(["say", "겹침", "--now", "끝 — 다 함", "--done"])
_m, _b = board.split((_d / "task.md").read_text())
assert _m.get("status") != "끝" and "지금: PR #1724 머지 기다림 — 다 함" in _b, _b
try:
    board.main(["done", "겹침"]); raise AssertionError("열린 PR 인데 닫힘")
except SystemExit as e:
    assert "PR #1724" in str(e)
_st["v"] = "MERGED"; board.main(["say", "겹침", "--done"])
assert board.split((_d / "task.md").read_text())[0]["status"] == "끝"
board.gh = _gh0; (_d / "task.md").write_text((_d / "task.md").read_text().replace("status: 끝", "status: 진행 중"))
_old = _tm.time() - 5 * 86400; import os as _os; _os.utime(_d / "task.md", (_old, _old))     # 사흘 넘게 손 안 댐 → 화면에 '멈춤'(Q2=B)
assert board.summary("겹침")["idle"] == 5 and board.summary("말하기")["idle"] == 0

import io as _io, sys as _sys, contextlib as _cl
_f.write_text(board.set_meta(_f.read_text(), "sid", "S-훅"))
def _hook(cmd, out, sid="S-훅"):
    _sys.stdin = _io.StringIO(json.dumps({"session_id": sid, "tool_input": {"command": cmd}, "tool_response": {"stdout": out}}))
    buf = _io.StringIO()
    with _cl.redirect_stdout(buf):
        board.main(["pr-hook"])
    _sys.stdin = _sys.__stdin__
    return buf.getvalue()
_g = "gh pr " + "create"
assert _hook("git push", "https://github.com/o/r/pull/77") == ""                        # PR 만들기가 아니면 아무것도
_o = _hook(f"cd x && PR_BRIEFED=1 {_g} -R o/r", "https://github.com/o/r/pull/77\n")
assert "o/r#77" in board.prs(_d) and "#" in json.loads(_o)["hookSpecificOutput"]["additionalContext"], _o
_o = _hook(f"{_g}", "https://github.com/o/r/pull/78", sid="남의-세션")
assert "묶을 진행 중 작업이 이 세션에 없다" in json.loads(_o)["hookSpecificOutput"]["additionalContext"]
# pr_poll — 문서의 'PR #N'(내가 연 열린 PR)을 묶고, 상태가 바뀌면 그 작업 세션에 알린다(gh 는 가짜)
_view = {"n": 1800, "title": "가짜", "url": "u", "state": "OPEN", "sha": "a", "conflict": False, "talk": 0,
         "checks": [{"name": "test", "st": "IN_PROGRESS"}]}
def _fake_gh(*a):
    return json.dumps(_open) if a[:2] == ("pr", "list") else json.dumps(_view) if a[2] == "1800" else None
_open = [1800]
_sent = []
board.gh, _real_put = _fake_gh, board._chan_put
board._chan_put = lambda hits, tid, content: _sent.append((tid, content)) or 1
_d2 = board.BOARD / "자동묶기"; _d2.mkdir()
(_d2 / "task.md").write_text("---\ntitle: 자동\n---\n## 알려 드릴 것\n- PR #1800 올렸어요 · #1801 은 남의 것\n")
board.pr_poll()
assert board.prs(_d2) == ["o/r#1800"] and _sent == [], (board.prs(_d2), _sent)       # 막 올린 PR — 묶기만
_view["checks"] = [{"name": "test", "st": "FAILURE"}, {"name": "review", "st": "SKIPPED"}]
board.pr_poll()
assert len(_sent) == 1 and "검사 실패: test" in _sent[0][1] and board.pr_state(_d2)["o/r#1800"]["note"]["sent"] == 1, _sent
board.pr_poll()
assert len(_sent) == 1                                                                           # 같은 실패는 다시 안 알림
_view["state"] = "MERGED"
board.pr_poll(); board.pr_poll()
assert "AI 리뷰 나옴" not in _sent[0][1]                                                                # 리뷰 건너뜀(test 실패)은 '통과'가 아니다
assert len(_sent) == 2 and "머지됨" in _sent[1][1]                                                 # 머지는 한 번, 그 뒤엔 안 본다
# 자동 묶기는 한 곳에 적힌 PR 만 — 둘이 적으면 안 묶고(남의 작업으로 알림 가지 않게), 진행 중이 끝난 것보다 먼저, 끝난 작업만 적었으면 거기로
_open = [1802, 1803, 1804]
for _n, _st, _txt in [("겹1", "진행 중", "PR #1802"), ("겹2", "진행 중", "PR #1802 충돌 풀었음"),
                      ("끝A", "끝", "PR #1803 · PR #1804"), ("진B", "진행 중", "PR #1803")]:
    (board.BOARD / _n).mkdir(); (board.BOARD / _n / "task.md").write_text(f"---\ntitle: t\nstatus: {_st}\n---\n{_txt}\n")
board.pr_poll()
assert board.prs(board.BOARD / "겹1") == board.prs(board.BOARD / "겹2") == [], "여러 작업에 적힌 PR 이 묶임"
assert board.prs(board.BOARD / "진B") == ["o/r#1803"] and board.prs(board.BOARD / "끝A") == ["o/r#1804"]
# 못 받은 알림은 세션이 붙을 때까지 다시 — 세션이 꺼져 있던 동안 난 충돌이 묻히지 않게
_open, _view = [1800], dict(_view, state="OPEN", sha="b", conflict=True, checks=[])
(_d2 / ".prs.json").write_text(json.dumps({"o/r#1800": dict(_view, fail=[], run=[], review=None, conflict=False)}))
_sent.clear(); board._chan_put = lambda hits, tid, content: 0
board.pr_poll()
assert board.pr_state(_d2)["o/r#1800"]["note"]["sent"] == 0                            # 듣는 세션 없음
board._chan_put = lambda hits, tid, content: _sent.append((tid, content)) or 1
board.pr_poll()
assert len(_sent) == 1 and "충돌 남" in _sent[0][1] and "지금 넣음" in _sent[0][1], _sent
assert board.pr_state(_d2)["o/r#1800"]["note"]["sent"] == 1
board.pr_poll()
assert len(_sent) == 1                                                                           # 받은 뒤엔 다시 안 보냄
board._chan_put = _real_put
print("pr ok")

# board list — 기본은 진행 중만
buf = _io.StringIO()
with _cl.redirect_stdout(buf):
    board.main(["list"])
assert "끝난 작업" in buf.getvalue() and "말하기" not in buf.getvalue(), buf.getvalue()           # 말하기는 위에서 --done
buf = _io.StringIO()
with _cl.redirect_stdout(buf):
    board.main(["list", "--all"])
assert "말하기" in buf.getvalue()
print("list ok")

# A2UI 식 질문 부품(12-07 #478) — 여러 개 고르기·입력 칸·고른 것 싣기·say --ask 모양 알림
_b = next(b for b in board.parse("## 정할 것\n### [ ] Q1. 무엇을 넣을까? (여러 개)\nA 단추(추천) · B 입력 칸 · C 검사\n✎ 기한: 12-10\n✎ 이름:\n") if b["type"] == "item")
assert _b["multi"] and [c["key"] for c in _b["choices"]] == ["A", "B", "C"], _b
assert _b["fields"] == [{"label": "기한", "value": "12-10"}, {"label": "이름", "value": ""}], _b["fields"]
assert board.shape(_b) == "여러 개 고르기 A·B·C 추천 A, 입력 칸 2개", board.shape(_b)
assert "A: 단추" in board.picked(_b, "A, C 둘 다") and "C: 검사" in board.picked(_b, "A, C 둘 다") and "B:" not in board.picked(_b, "A, C 둘 다")
assert "A: 단추" in board.picked(_b, "ㅇㅋ") and board.picked(_b, "글로만 답") == ""
_b1 = next(b for b in board.parse("## 정할 것\n### [ ] Q1. 여러 개 파일을 지울까?\nA 지움 · B 둠\n") if b["type"] == "item")
assert not _b1["multi"] and board.shape(_b1) == "단추 A·B — 추천 표시 없음"          # '여러 개' 낱말만으론 안 켜짐 — '(여러 개)' 일 때만
assert "(고른 것 B: 둠)" in board.picked(_b1, "B")
import contextlib as _cl2, io as _io2, os as _os2, tempfile as _tf2, pathlib as _pl2
_t = _pl2.Path(_tf2.mkdtemp()) / "모양"; _t.mkdir()
(_t / "task.md").write_text(DOC, encoding="utf-8")
_real_board = board.BOARD; board.BOARD = _t.parent
_err, _out = _io2.StringIO(), _io2.StringIO()
with _cl2.redirect_stderr(_err), _cl2.redirect_stdout(_out):
    board.main(["say", "모양", "--ask", "### [ ] Q9. 열린 질문\n그냥 물음"])
    board.main(["say", "모양", "--ask", "### [ ] Q10. 고를 것\nA 이것(추천) · B 저것"])
assert "글로만 답" in _out.getvalue() and "단추 A·B 추천 A" in _out.getvalue(), _out.getvalue()
assert _err.getvalue().count("알림: Q9") == 1 and "Q10" not in _err.getvalue(), _err.getvalue()
board.BOARD = _real_board
print("parts ok")

# 결정된 질문에 덧붙인 말도 배달(12-07 #478) · '⇒' 를 붙여 넘겨도 하나만
assert board.say_lines("⇒ ⇒ 답") == ["", "⇒ 답"] and board.say_lines("답\n둘째") == ["", "⇒ 답", "둘째"]
_t2 = _pl2.Path(_tf2.mkdtemp()) / "결정뒤"; _t2.mkdir()
(_t2 / "task.md").write_text(DOC.replace("### [v] Q3. 끝난 것\n-> ㅇㅋ", "### [v] Q3. 끝난 것\n-> ㅇㅋ\n⇒ 반영\n-> 그런데 이건?"), encoding="utf-8")
board.send(_t2, ["Q3"])
_r = board.report_text("결정뒤", _t2)
assert "Q3. 끝난 것" in _r and "그런데 이건?" in _r, _r
(_t2 / ".seen").write_text("배달함", encoding="utf-8")                          # 배달됨
board.send(_t2, ["Q1"])
assert "그런데 이건?" not in board.report_text("결정뒤", _t2)                      # 안 보낸 옛 결정 질문은 안 실림
print("decided-followup ok")

# 긴 첫 줄 알림(12-07 #478 "글이 너무많은데?")
_e = _io2.StringIO()
with _cl2.redirect_stderr(_e):
    board.wordy("짧은 결론\n" + "가" * 300, "Q1 답"); board.wordy("- 짧음\n  - " + "나" * 300, "보고")
assert _e.getvalue() == "", _e.getvalue()                                                # 아랫줄은 길어도 된다(접힘)
with _cl2.redirect_stderr(_e):
    board.wordy("가" * 130, "Q1 답")
assert "130자" in _e.getvalue()
print("wordy ok")

# 화면용 설명·선택지 카드 아랫줄(12-07 #478 "구글a2ui봐봐 어떻게 그려주는지")
_cs = board.choices("어느 쪽? A 막는다(추천 — 두 번 주문 사고) · B 경고만(눌림 표시) · C 그대로")
assert [(c["label"], c["more"]) for c in _cs] == [("막는다", "두 번 주문 사고"), ("경고만", "눌림 표시"), ("그대로", "")], _cs
assert board.desc_ui("설명 줄\n어느 쪽? A 막는다(추천) · B 그대로\n✎ 기한: 1\n끝 줄", board.choices("설명 줄\n어느 쪽? A 막는다(추천) · B 그대로")) == "설명 줄\n어느 쪽?\n\n끝 줄"
assert board.desc_ui("A 가 · B 나", board.choices("A 가 · B 나")) == ""
print("desc_ui ok")

_cs = board.choices("A 고침(추천 — 10분 넘게 안 오면 '연락 없음 · N시간 전 값'으로 회색. PR 하나) · B 그대로")
assert [c["key"] for c in _cs] == ["A", "B"] and _cs[0]["more"].endswith("PR 하나") and _cs[0]["more"].startswith("10분"), _cs
print("split_dot ok")

# 세션이 짜는 화면(a2ui) 검사(12-07 #478 "굉장히 플렉서블해")
_ok = "```a2ui\nroot = Card(Column([Text(\"제목 (괄호)\", \"h2\"), Button(Text(\"올림\"), \"primary\", Event(\"push\", {n: 4}))]))\n```"
assert board.a2ui_check("앞 글\n" + _ok + "\n뒤 글") == [], board.a2ui_check(_ok)
assert board.a2ui_check("```a2ui\nroot = Card(Foo(\"a\")\n```") == ["모르는 부품 Foo", "'(' ')' 짝이 안 맞음"], board.a2ui_check("```a2ui\nroot = Card(Foo(\"a\")\n```")
assert board.a2ui_check("```a2ui\nx = Text(\"a\")\n```") == ["root = … 가 없음"]
_b = next(b for b in board.parse("## 정할 것\n### [ ] Q1. 올릴까?\n" + _ok + "\n") if b["type"] == "item")
assert board.shape(_b) == "화면(a2ui)", board.shape(_b)
print("a2ui ok")

# 일하는 중에 보낸 말 뒤에 세션 ⇒ 가 먼저 붙어도 배달 글에 실린다(12-08 #478 Q2 빈 배달) · 배달 전 두 번 보내면 둘 다
_t3 = _pl2.Path(_tf2.mkdtemp()) / "들고있음"; _t3.mkdir()
(_t3 / "task.md").write_text(DOC.replace("### [v] Q3. 끝난 것\n-> ㅇㅋ", "### [v] Q3. 끝난 것\n-> ㅇㅋ\n-> 카드 안에 카드는 별로\n⇒ 올렸습니다"), encoding="utf-8")
board.send(_t3, ["Q3"], "카드 안에 카드는 별로")
board.send(_t3, ["메모"], "메모로 한 말")
_r = board.report_text("들고있음", _t3)
assert "Q3. 끝난 것" in _r and "카드 안에 카드는 별로" in _r and "메모로 한 말" in _r, _r
_os2.utime(_t3 / ".sent", ns=(1, 1)); (_t3 / ".seen").write_text("배달함", encoding="utf-8"); _os2.utime(_t3 / ".seen", ns=(2, 2))   # 배달됨(같은 시계 틱 피함)
board.send(_t3, ["Q1"])
assert "카드 안에 카드는 별로" not in board.report_text("들고있음", _t3)            # 배달된 뒤엔 다시 안 실림
board.BOARD = _t3.parent
board.send(_t3, ["메모"], "일하는 중에 한 말")
_err = _io2.StringIO()
with _cl2.redirect_stderr(_err), _cl2.redirect_stdout(_io2.StringIO()):
    board.main(["say", "들고있음", "--now", "하는 중"])
assert "아직 안 받은 [보내기]" in _err.getvalue() and "메모: 일하는 중에 한 말" in _err.getvalue(), _err.getvalue()   # 묶인 말을 보여 준다
board.BOARD = _real_board
(_t3 / "task.md").write_text(board.set_meta((_t3 / "task.md").read_text(encoding="utf-8"), "status", "끝"), encoding="utf-8")
board.BOARD = _t3.parent
with _cl2.redirect_stderr(_io2.StringIO()), _cl2.redirect_stdout(_io2.StringIO()):
    board.main(["say", "들고있음", "--ask", "### [ ] Q20. 끝난 뒤 새 질문\nA 예 · B 아니오"])
assert board.split((_t3 / "task.md").read_text(encoding="utf-8"))[0]["status"] == "진행 중"   # 끝난 작업에 새 질문 = 다시 엶
board.BOARD = _real_board
print("held-said ok")

# 같은 자리 화면 바꾸기(say --ui, A2UI updateComponents) · 단추 누름 배달엔 --ui 안내(12-08 #478 "인터랙션한듯한 ui")
_t4 = _pl2.Path(_tf2.mkdtemp()) / "화면"; _t4.mkdir()
(_t4 / "task.md").write_text(DOC.replace("### [v] Q3. 끝난 것\n-> ㅇㅋ", "### [ ] Q3. 올릴까?\n```a2ui\nroot = Button(Text(\"올림\"), \"primary\", Event(\"push\"))\n```\n-> 올림\n(누름: push)"), encoding="utf-8")
board.send(_t4, ["Q3"], "올림\n(누름: push)")
assert "--ui <Q|메모>" in board.report_text("화면", _t4)
board.BOARD = _t4.parent
with _cl2.redirect_stderr(_io2.StringIO()), _cl2.redirect_stdout(_io2.StringIO()):
    board.main(["say", "화면", "--ui", "Q3", 'root = Text("올렸습니다 ✓", "h4")'])
_x = (_t4 / "task.md").read_text(encoding="utf-8")
assert 'root = Text("올렸습니다 ✓", "h4")' in _x and "Event(\"push\")" not in _x and "-> 올림" in _x and _x.rstrip().endswith("⇒ (화면 바꿈)") is False, _x
assert next(b for b in board.parse(board.split(_x)[1]) if b.get("id") == "Q3")["entries"][-1]["text"] == "(화면 바꿈)"   # 차례가 사용자에게
_err = _io2.StringIO()
with _cl2.redirect_stderr(_err), _cl2.redirect_stdout(_io2.StringIO()):
    board.main(["say", "화면", "--ui", "Q3", '```a2ui\nroot = Card(Foo("a"))\n```'])          # 펜스째 줘도 되고, 틀리면 알림
assert "모르는 부품 Foo" in _err.getvalue() and _x.count("```a2ui") == (_t4 / "task.md").read_text(encoding="utf-8").count("```a2ui")
assert (_t4 / "task.md").read_text(encoding="utf-8").count("⇒ (화면 바꿈)") == 1                     # 연달아 바꾸면 기록은 한 줄
try:
    with _cl2.redirect_stderr(_io2.StringIO()):
        board.main(["say", "화면", "--ui", "Q1", 'root = Text("x")']); raise AssertionError("화면 없는 질문이 통과")
except SystemExit as e:
    assert "a2ui 화면이 없음" in str(e.code)
board.BOARD = _real_board
print("ui ok")

# 일하는 중 미리 알림(12-08 #479 "내가 물어본거 왜 대답을 안해?") — 보낼 때마다 한 번, 정식 배달 글엔 '이미 보였다' 표시
import queue as _qu
_t5 = _pl2.Path(_tf2.mkdtemp()) / "미리"; _t5.mkdir()
(_t5 / "task.md").write_text(DOC, encoding="utf-8")
board.send(_t5, ["메모"], "지금 이건 뭘로 구현했어?")
_q5 = _qu.Queue(); board._chans["m5"] = {"q": _q5, "pid": 0}
_cs5 = board.claude_session; board.claude_session = lambda pid: {"status": "idle"}
assert not board._peek("m5", "미리", _t5)   # 쉬는 세션엔 미리 알림 안 함(곧 정식 배달)
board.claude_session = lambda pid: {"status": "busy"}
assert board._peek("m5", "미리", _t5) and not board._peek("m5", "미리", _t5)   # 같은 보내기엔 한 번만
_c5 = _q5.get_nowait()["params"]["content"]
assert "미리 알림" in _c5 and "지금 이건 뭘로 구현했어?" in _c5 and "승인으로 쓰지 않는다" in _c5, _c5
assert "이미 답했으면" in board.report_text("미리", _t5, channel=True)
board.send(_t5, ["메모"], "또 보냄"); _os2.utime(_t5 / ".sent", ns=(5, 5))
assert board._peek("m5", "미리", _t5) and "또 보냄" in _q5.get_nowait()["params"]["content"]   # 새로 보내면 또
assert "이미 답했으면" not in board.report_text("미리", _t5) 
del board._chans["m5"]; board.claude_session = _cs5
print("peek ok")

# 긴 글 검사 — 그림 없이 글만 길면 say 가 되돌려 보낸다(12-08 "텍스트로 쭉쭉쭉보여주는게 아니라")
_long = "가나다라마바사아자차 " * 40
assert board.wall(_long) > 0 and board.wall("짧은 답") == 0
assert board.wall(_long + "\n| a | b |\n|---|---|\n| 1 | 2 |") == 0 and board.wall(_long + "\n![](img/x.png)") == 0
assert board.wall(_long + "\n```mermaid\nflowchart LR\n a-->b\n```") == 0
board.BOARD = _t5.parent
try:
    with _cl2.redirect_stdout(_io2.StringIO()):
        board.main(["say", "미리", "--memo", _long]); raise AssertionError("긴 글이 통과")
except SystemExit as e:
    assert "그림 없이 글만" in str(e.code), e.code
with _cl2.redirect_stdout(_io2.StringIO()):
    board.main(["say", "미리", "--memo", _long, "--plain"])   # 정말 글이어야 할 때
assert "보여 준다" in board.report_text("미리", _t5, channel=True)   # 받을 때마다 안내
board.BOARD = _real_board
print("wall ok")

# 이상한 상황 자동 리포트(12-08 #483) — 받는 곳(issues: yes) 세션에 '(보드 자동 리포트)', 받는 곳 자신 것은 안 잡음
_ib = _pl2.Path(_tf2.mkdtemp()); board.BOARD = _ib
for _n, _m in (("받는곳", "issues: yes\n"), ("일터", "")):
    (_ib / _n).mkdir(); (_ib / _n / "task.md").write_text(DOC.replace("---\n", "---\n" + _m, 1) if _m else DOC, encoding="utf-8")
assert board.issue_inbox()[0] == "받는곳"
with _cl2.redirect_stdout(_io2.StringIO()):
    board.main(["say", "일터", "--now", "⛔ 막힘 — #481 에 'ㄱ' 보내시면 넣고 재기동"])
board.send(_ib / "일터", ["메모"], "내가 물어본거 왜 대답을 안해?")
with _cl2.redirect_stdout(_io2.StringIO()):
    board.main(["say", "일터", "--memo", "그림:\n```mermaid\nflowchart LR\n a[⛔ 막힘 남음] --> b\n```"])   # 그림 속 ⛔ 는 리포트 안 함
    board.main(["say", "일터", "--memo", "잡는 것: 정정('틀렸습니다')·`정정:` 같은 말"])   # 따옴표 속 말은 정정이 아니다(12-08 #478)
board.issue("받는곳", "자기 것", "안 잡혀야 함")
_rs = [json.loads(x) for x in (_ib / ".issues.jsonl").read_text(encoding="utf-8").splitlines()]
assert sorted(r["why"][:6] for r in _rs) == sorted(["사용자에게 ", "세션이 막힘", "사용자가 문"]), _rs
assert "'ㄱ'" not in (_ib / "일터" / "task.md").read_text(encoding="utf-8") and "아무 말이나 보내시면" in (_ib / "일터" / "task.md").read_text(encoding="utf-8")   # 리포트하고 글은 바꿔 씀
with _cl2.redirect_stdout(_io2.StringIO()):
    board.main(["say", "일터", "--now", "⛔ 막힘 그대로 — 시험은 통과, 저장만 기다림"])   # 같은 막힘의 글만 바뀜 → 다시 리포트 안 함(#503)
assert (_ib / ".issues.jsonl").read_text(encoding="utf-8").count("세션이 막힘") == 1
with _cl2.redirect_stdout(_io2.StringIO()):
    board.main(["say", "일터", "--report", "넣고 재기동함", "--done"])   # 지금 줄(⛔)을 안 고치고 닫음 → 보드가 '끝'으로 + 리포트
assert board.doing(board.brief(board.split((_ib / "일터" / "task.md").read_text(encoding="utf-8"))[1])).startswith("끝")
assert "안 고치고 닫음" in (_ib / ".issues.jsonl").read_text(encoding="utf-8")
_dn = "---\ntitle: x\n---\n## 요약\n지금: #503 으로 넘김 — 여기서는 끝\n"
assert board.close_now(_dn, "x") == _dn   # 이미 끝이라 쓴 줄은 그대로, 리포트도 없음(12-08 #499)
_qi = _qu.Queue(); board._chans["mi"] = {"q": _qi, "pid": 0}
_ct = board.chan_targets; board.chan_targets = lambda meta: ["mi"] if meta.get("issues") == "yes" else []
with _cl2.redirect_stdout(_io2.StringIO()):
    board.issue_poll(); board.issue_poll()
_c = _qi.get_nowait()["params"]["content"]
assert _qi.empty() and "보드 자동 리포트" in _c and "'ㄱ'" in _c and "왜 대답을 안해" in _c, _c   # 한 번에 묶어서, 한 번만
board.chan_targets = _ct; del board._chans["mi"]; board.BOARD = _real_board
print("issue ok")
