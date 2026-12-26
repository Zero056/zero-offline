"""Developer check: the packaged services with the main site really switched off and on. Hidden browser."""
import base64, json, os, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
PROG = Path(os.environ["OFFLINE_PROGRAM"]); sys.path.insert(0, str(PROG / "app")); import win_compat, runtime
from websockets.sync.client import connect
NET = sys.argv[1]; n = 0; t0 = time.time()
def net(x): print(f"{time.time()-t0:.0f}s", subprocess.run(["wsl", "-d", "Ubuntu-22.04", "--", "bash", NET, x], capture_output=True, text=True).stdout.strip(), flush=True)
r = runtime.Runtime("http://127.0.0.1:8102"); r.start_base(); r.start_services(); base = f"http://127.0.0.1:{r.web_port}"
p = subprocess.Popen([r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "--headless=new", "--remote-debugging-port=9555", f"--user-data-dir={tempfile.mkdtemp()}", "--window-size=1280,820", "about:blank"], stderr=subprocess.DEVNULL)
try:
	for _ in range(60):
		try: ws = connect([x for x in json.load(urllib.request.urlopen("http://127.0.0.1:9555/json")) if x["type"] == "page"][0]["webSocketDebuggerUrl"], max_size=None); break
		except Exception: time.sleep(0.3)
	def cdp(method, **params):
		global n; n += 1; ws.send(json.dumps({"id": n, "method": method, "params": params}))
		while True:
			m = json.loads(ws.recv(timeout=30))
			if m.get("id") == n: return m.get("result", m)
	def js(c): x = cdp("Runtime.evaluate", expression=c, returnByValue=True, awaitPromise=True); return x.get("result", {}).get("value", x.get("exceptionDetails"))
	def until(what, code, limit):
		s = time.time()
		while not js(code):
			if time.time() - s > limit: print("PROBLEM:", what, "not within", limit); return
			time.sleep(0.3)
		print(f"ok: {what} after {time.time()-s:.1f}s", flush=True)
	cdp("Page.navigate", url=base + "/login"); time.sleep(2)
	js("fetch('/api/method/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({usr:'cashier@lab.test',pwd:'Lab-pass-9041!'})}).then(r=>r.status)")
	cdp("Page.navigate", url=base + "/app/customer"); time.sleep(3); js("window.A=[];const o=frappe.show_alert;frappe.show_alert=function(m){A.push(m.message);return o.apply(this,arguments)}"); until("desk with badge, online", "document.getElementById('offline-sync-badge') && document.getElementById('offline-sync-bar').hidden", 30)
	net("off"); until("offline strip", "!document.getElementById('offline-sync-bar').hidden", 25); print("message:", js("A.join(\" / \")"))
	js("frappe.db.insert({doctype:'Customer',customer_name:'Offline '+Date.now(),customer_type:'Individual'}).then(d=>{window.C=d.name})"); until("customer saved offline", "window.C", 15)
	until("strip counts it", "/\\d/.test(document.getElementById('offline-sync-bar').textContent)", 10); print(js("document.getElementById('offline-sync-bar').textContent"))
	Path(sys.argv[2]).write_bytes(base64.b64decode(cdp("Page.captureScreenshot", format="png")["data"]))
	net("on"); until("strip gone", "document.getElementById('offline-sync-bar').hidden", 25); print("message:", js("A.join(\" / \")"))
	until("work sent", "document.getElementById('offline-sync-badge').textContent=='Synced' && offline_sync.last.waiting==0", 40)
finally: p.kill(); r.stop()
