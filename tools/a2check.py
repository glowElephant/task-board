"""a2ui 화면 전수 검사 — ```a2ui 가 든 작업(인자 없으면 전부)을 헤드리스 크롬으로 열어 그린 화면 수·못 그린 오류·빈 화면·자바스크립트 예외를 적는다.
화면 그리기(index.html a2uiToV1·a2Mount)나 부품 묶음(web/vendor/ui.js)을 바꾼 뒤 돌린다. 쓰기: python3 tools/a2check.py [작업 …]"""
import json, subprocess, time, urllib.request, websocket, sys, tempfile, urllib.parse
D = tempfile.mkdtemp(prefix="a2chk-")
ch = subprocess.Popen(["google-chrome", "--headless=new", "--remote-debugging-port=9357", f"--user-data-dir={D}", "--no-first-run", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try: urllib.request.urlopen("http://127.0.0.1:9357/json"); break
    except Exception: time.sleep(0.2)
t = json.loads(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:9357/json/new?about:blank", method="PUT")).read())
c = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=30, suppress_origin=True); n = [0]; exc = []
def cdp(m, **p):
    n[0] += 1; c.send(json.dumps({"id": n[0], "method": m, "params": p}))
    while True:
        r = json.loads(c.recv())
        if r.get("method") == "Runtime.exceptionThrown": exc.append(json.dumps(r["params"]["exceptionDetails"].get("exception", {}).get("description", ""))[:200])
        if r.get("id") == n[0]: return r.get("result", {})
cdp("Runtime.enable"); cdp("Emulation.setDeviceMetricsOverride", width=1100, height=900, deviceScaleFactor=1, mobile=False)
for tid in sys.argv[1:] or [l.split('/')[-2] for l in __import__('glob').glob(__import__('os').path.expanduser('~/board/*/task.md')) if '\n```a2ui' in open(l, encoding='utf-8').read()]:
    cdp("Page.navigate", url="http://localhost:8770/#" + urllib.parse.quote(tid)); time.sleep(3.5)
    v = cdp("Runtime.evaluate", expression="(()=>{const a=[...document.querySelectorAll('#page .a2ui')]; return [a.length, a.filter(x=>x.querySelector('.a-err')).map(x=>x.querySelector('.a-err b').textContent.slice(0,140)), document.querySelectorAll('#page .a2slot').length, a.filter(x=>x.getBoundingClientRect().height<8).length]})()", returnByValue=True)["result"]["value"]
    print(tid, "화면", v[0], "남은자리", v[2], "빈높이", v[3], "오류", v[1])
print("예외:", exc[:5]); ch.terminate()
