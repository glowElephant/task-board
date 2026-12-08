"""움직임 시험 — 사람처럼 눌러(실제 마우스 이벤트) 화면이 바뀌는 순간을 0.05~0.1초 간격으로 찍는다. 프레임마다 스크롤·화면 상자 위치를 적는다.
동작 검사(눌렀나·값이 갔나)만으론 '딱딱함'(툭 밀림·한 번에 바뀜·늦은 반응)을 못 잡는다 — 12-08 #478 사용자 "테스트는해보고 올리는거야? 굉장히 딱딱하게 움직이는데".
쓰기: python3 feel.py <주소> <폭> <높이> <질문id> <단추 글> <몇 초 뒤 세션 답> [세션 답 명령 …]
  예) python3 feel.py "http://localhost:8770/#시험" 1280 900 Q9 신청 3 board say 시험 --ui Q9 'root = Text("받음")'
결과: 찍은 폴더(log.txt · fNNN.png)를 마지막 줄에 알린다. 필요: google-chrome, pip websocket-client."""
import base64, json, subprocess, sys, tempfile, time, urllib.request, os, websocket
OUT = tempfile.mkdtemp(prefix="board-feel-"); S = OUT
url, w, hgt, qid, label, ui_at = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5], float(sys.argv[6])
ui_cmd = sys.argv[7:]   # ui_at 초에 돌릴 명령(세션 답 흉내)
ch = subprocess.Popen(["google-chrome", "--headless=new", "--remote-debugging-port=9355", f"--user-data-dir={OUT}/chrome", "--no-first-run", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try: urllib.request.urlopen("http://127.0.0.1:9355/json"); break
    except Exception: time.sleep(0.2)
t = json.loads(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:9355/json/new?about:blank", method="PUT")).read())
c = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=30, suppress_origin=True); n = [0]
def cdp(m, **p):
    n[0] += 1; c.send(json.dumps({"id": n[0], "method": m, "params": p}))
    while True:
        r = json.loads(c.recv())
        if r.get("id") == n[0]: return r.get("result", {})
def js(x): return cdp("Runtime.evaluate", expression=x, awaitPromise=True, returnByValue=True).get("result", {}).get("value")
cdp("Emulation.setDeviceMetricsOverride", width=w, height=hgt, deviceScaleFactor=1, mobile=w < 600)
cdp("Page.navigate", url=url); time.sleep(4)
js(f"document.getElementById('q-{qid}').scrollIntoView({{block:'center'}})"); time.sleep(0.5)
probe = f"(()=>{{const q=document.getElementById('q-{qid}'), s=q&&q.querySelector('.a2ui'), r=s&&s.getBoundingClientRect(); return [Math.round(document.getElementById('main')?.scrollTop||0), Math.round(scrollY), r?Math.round(r.top)+'/'+Math.round(r.height):'-', s?s.className:'-', (q?.querySelector('.a-wait')||{{}}).textContent||''].join(' ')}})()"
t0 = time.time(); clicked = ran = False; i = 0; log = []
while time.time() - t0 < ui_at + 6:
    el = time.time() - t0
    if not clicked and el > 1.0:
        pos = js(f"(()=>{{const all=r=>[...r.querySelectorAll('*')].flatMap(e=>[e,...(e.shadowRoot?all(e.shadowRoot):[])]); const b=all(document.getElementById('q-{qid}')).find(b=>b.tagName==='BUTTON'&&b.textContent.trim()==='{label}'); const r=b.getBoundingClientRect(); return [r.x+r.width/2, r.y+r.height/2]}})()")   # 그림자 DOM(공식 A2UI 부품) 안 단추도
        for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
            cdp("Input.dispatchMouseEvent", type=typ, x=pos[0], y=pos[1], button="left", clickCount=1)
        clicked = True; log.append(f"{el:5.2f} CLICK")
    if not ran and el > ui_at and ui_cmd:
        subprocess.Popen(ui_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); ran = True; log.append(f"{el:5.2f} SESSION-UI")
    open(f"{OUT}/f{i:03d}.png", "wb").write(base64.b64decode(cdp("Page.captureScreenshot", format="png")["data"]))
    log.append(f"{time.time()-t0:5.2f} f{i:03d} {js(probe)}"); i += 1
open(f"{OUT}/log.txt", "w").write("\n".join(log)); print("\n".join(log)); print("찍은 곳:", OUT)
ch.terminate()
