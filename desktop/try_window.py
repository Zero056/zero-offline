"""Developer check: uses the real program window from the setup page to the desk, through its debugging port."""
import base64, json, os, subprocess, sys, time, urllib.request
from pathlib import Path
from websockets.sync.client import connect
prog, out = Path(os.environ["OFFLINE_PROGRAM"]), Path(sys.argv[1]); fresh = "--fresh" in sys.argv
env = {**os.environ, "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": "--remote-debugging-port=9333"}
p = subprocess.Popen([str(prog / "python" / "pythonw.exe"), str(prog / "app" / "main.py"), "--site", "http://127.0.0.1:8102"], env=env); t = time.time(); n = 0
def page():
	for _ in range(60):
		try: return [x for x in json.load(urllib.request.urlopen("http://127.0.0.1:9333/json", timeout=2)) if x["type"] == "page"][0]
		except Exception: time.sleep(0.5)
	raise SystemExit("no window")
def cdp(method, **params):
	global n; n += 1
	with connect(page()["webSocketDebuggerUrl"], max_size=None) as ws:
		ws.send(json.dumps({"id": n, "method": method, "params": params}))
		while True:
			m = json.loads(ws.recv(timeout=20))
			if m.get("id") == n: return m.get("result", m)
def js(code): return cdp("Runtime.evaluate", expression=code, returnByValue=True)["result"].get("value")
def shot(name): (out / name).write_bytes(base64.b64decode(cdp("Page.captureScreenshot", format="png")["data"])); print(f"{time.time()-t:.0f}s", name, js("location.href + ' | ' + document.title"), flush=True)
try:
	if fresh:
		while not js("typeof askLogin === 'function' && !document.getElementById('login').hidden"): time.sleep(0.5)
		shot("1-setup.png"); js("document.getElementById('user').value='cashier@lab.test';document.getElementById('password').value='wrong';document.querySelector('button').click()")
		while not js("!document.getElementById('error').hidden"): time.sleep(0.5)
		print("wrong password says:", js("document.getElementById('error').textContent"))
		js("document.getElementById('user').value='cashier@lab.test';document.getElementById('password').value='Lab-pass-9041!';document.querySelector('button').click()"); time.sleep(9); shot("2-progress.png")
	while not (js("location.pathname") or "").startswith(("/app", "/desk")): time.sleep(1); assert time.time() - t < 240, js("document.body.innerText")
	print(f"desk open after {time.time()-t:.1f}s"); time.sleep(6); shot("3-desk.png")
	js("window.T=[];document.addEventListener('click',e=>T.push('CLICK trusted='+e.isTrusted+' '+e.clientX+','+e.clientY+' detail='+e.detail+' '+e.target.outerHTML.slice(0,120)+' '+new Error().stack.split('\\n').slice(2,9).map(x=>x.trim().slice(0,90)).join(' < ')),true);for(const k of ['pushState','replaceState']){const o=history[k];history[k]=function(a,b,u){T.push(k+' '+u+' '+new Error().stack.split('\\n').slice(2,9).map(x=>x.trim().slice(0,90)).join(' < '));return o.apply(this,arguments)}}")
	for name, code in [("4-list", "frappe.set_route('List','Sales Invoice','List')"), ("5-offline", "frappe.set_route('Workspaces','Offline')"), ("6-offline-url", "location.href='/desk/offline'")]:
		js(code); time.sleep(5); shot(name + ".png")
		if name[0] == "4" and "--trace" in sys.argv: print("\n".join(json.loads(js("JSON.stringify(T)")))[:3500], js("JSON.stringify(frappe.route_history)"))
	for e in sys.argv[2:]:
		if not e.startswith("--"): print(e, "=>", js(e))
	print("badge:", js("(document.getElementById('offline-sync-badge')||{}).textContent"))
finally:
	subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-Process -Id {p.pid}).CloseMainWindow()"], capture_output=True)
	try: p.wait(25); print("closed cleanly", p.returncode)
	except subprocess.TimeoutExpired: p.kill(); print("had to be stopped")
