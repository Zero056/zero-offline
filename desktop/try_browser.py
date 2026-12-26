"""Developer check: opens lab pages in a hidden browser. try_browser.py <host:port> <out> <name>=<path or js:code> ..."""
import base64, json, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from websockets.sync.client import connect
host, out = sys.argv[1], Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True); n = 0; port = 9400 + hash(host) % 90
p = subprocess.Popen([r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={tempfile.mkdtemp()}", "--window-size=1280,820", "--no-first-run", f"--host-resolver-rules=MAP {host.split(':')[0]} 127.0.0.1", "about:blank"], stderr=subprocess.DEVNULL)
for _ in range(60):
	try: ws = connect([x for x in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json")) if x["type"] == "page"][0]["webSocketDebuggerUrl"], max_size=None); break
	except Exception: time.sleep(0.3)
def cdp(method, **params):
	global n; n += 1; ws.send(json.dumps({"id": n, "method": method, "params": params}))
	while True:
		m = json.loads(ws.recv(timeout=30))
		if m.get("id") == n: return m.get("result", m)
def js(code): r = cdp("Runtime.evaluate", expression=code, returnByValue=True, awaitPromise=True); return r.get("result", {}).get("value", r.get("exceptionDetails"))
try:
	cdp("Page.navigate", url=f"http://{host}/login"); time.sleep(3)
	print("login", js("fetch('/api/method/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({usr:'cashier@lab.test',pwd:'Lab-pass-9041!'})}).then(r=>r.status)"))
	for a in sys.argv[3:]:
		name, what = a.split("=", 1)
		if what.startswith("js:"): print(name, js(what[3:])); time.sleep(2); 
		else: cdp("Page.navigate", url=f"http://{host}{what}"); time.sleep(8)
		(out / f"{name}.png").write_bytes(base64.b64decode(cdp("Page.captureScreenshot", format="png")["data"])); print(name, js("location.pathname+' | '+document.title"))
finally: p.kill()
