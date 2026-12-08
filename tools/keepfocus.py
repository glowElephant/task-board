"""쓰는 칸 지키기 시험 — 메모 칸에 한글을 조합하는 중에 세션 답이 들어와도 커서·조합·글이 그대로이고, Enter 로 보낸 뒤에도 커서가 칸에 남는지.
12-08 #483: 화면을 다시 그릴 때 칸을 새로 만들어 Enter 보내기 뒤 커서가 빠졌고, 쓰는 중엔 답이 안 그려졌다(조합이 깨질까 봐 막아 둠).
쓰기: python3 tools/keepfocus.py [작업=미리알림-시험]  (보드 http://localhost:8770 이 떠 있어야 함, 그 작업 메모에 시험 글이 쌓인다). 필요: google-chrome, websocket-client."""
import json, subprocess, sys, tempfile, time, urllib.parse, urllib.request, websocket
tid = sys.argv[1] if len(sys.argv) > 1 else "미리알림-시험"; P = 9361
ch = subprocess.Popen(["google-chrome", "--headless=new", f"--remote-debugging-port={P}", f"--user-data-dir={tempfile.mkdtemp(prefix='keepfocus-')}", "--no-first-run", "about:blank"],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try: urllib.request.urlopen(f"http://127.0.0.1:{P}/json"); break
    except Exception: time.sleep(0.2)
t = json.loads(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{P}/json/new?about:blank", method="PUT")).read())
c = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=30, suppress_origin=True); n = [0]
def cdp(m, **p):
    n[0] += 1; c.send(json.dumps({"id": n[0], "method": m, "params": p}))
    while True:
        r = json.loads(c.recv())
        if r.get("id") == n[0]: return r.get("result", {})
def js(x): return cdp("Runtime.evaluate", expression=x, awaitPromise=True, returnByValue=True).get("result", {}).get("value")
TA = "document.querySelector('#q-메모 textarea')"
state = lambda: js(f"(()=>{{const a=document.activeElement; return {{focus: a===({TA}), value: {TA}.value}}}})()")
cdp("Emulation.setDeviceMetricsOverride", width=1280, height=900, deviceScaleFactor=1, mobile=False)
cdp("Page.navigate", url="http://localhost:8770/#" + urllib.parse.quote(tid)); time.sleep(4)
stamp = time.strftime("%H%M%S"); bad = []
js(f"{TA}.scrollIntoView({{block:'end'}}); {TA}.focus()"); cdp("Input.insertText", text="가나")
cdp("Input.imeSetComposition", text="ㄷ", selectionStart=1, selectionEnd=1)      # 'ㄷ' 조합 중
subprocess.run(["board", "say", tid, "--memo", f"조합 중 들어온 답 {stamp}"], capture_output=True); time.sleep(1.5)
s1 = state(); drawn = js(f"document.body.innerText.includes('조합 중 들어온 답 {stamp}')"); entered = js("document.querySelectorAll('.say.enter').length")
cdp("Input.insertText", text="다")                                                 # 조합 끝 → '다'
s2 = state()
for ty in ("rawKeyDown", "keyUp"): cdp("Input.dispatchKeyEvent", type=ty, key="Enter", code="Enter", windowsVirtualKeyCode=13)
time.sleep(1.5); s3 = state()
sent = subprocess.run(["grep", "-c", "^-> 가나다$", f"{__import__('os').path.expanduser('~')}/board/{tid}/task.md"], capture_output=True, text=True).stdout.strip()
checks = [("답이 들어와도 커서가 칸에", s1["focus"]), ("답이 그려짐(쓰는 중에도)", drawn), ("새 말풍선이 움직임(.enter)", entered > 0),
          ("조합이 안 깨짐 → '가나다'", s2["value"] == "가나다"), ("Enter 로 보냄", sent not in ("", "0")), ("보낸 뒤 칸 비움", s3["value"] == ""),
          ("보낸 뒤에도 커서가 칸에", s3["focus"])]
for name, ok in checks: print(("ok  " if ok else "실패 ") + name)
c.close(); ch.terminate(); sys.exit(0 if all(ok for _, ok in checks) else 1)
