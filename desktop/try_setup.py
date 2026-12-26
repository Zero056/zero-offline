"""Developer check: full first setup against the lab, without the window."""
import os, sys, time, traceback, urllib.request, json
sys.path.insert(0, os.path.join(os.environ["OFFLINE_PROGRAM"], "app"))
import win_compat, runtime
r = runtime.Runtime(os.environ.get("OFFLINE_TEST_SITE", "http://127.0.0.1:8102")); t = time.time(); say = lambda *a: print(f"{time.time()-t:5.1f}s", *a, flush=True)
try:
	r.start_base(); say("database and cache running")
	if not r.ready:
		if "--no-shortcut" in sys.argv: runtime.create_shortcuts = lambda a: None
		seen = set(); r.setup(os.environ.get("OFFLINE_TEST_USER", "cashier@lab.test"), os.environ.get("OFFLINE_TEST_PASSWORD", "Lab-pass-9041!"), lambda s, i, n: s in seen or (seen.add(s), say(s, i, n)))
		say("local copy built")
	r.start_services(); say("web answers on", r.web_port)
	b = f"http://127.0.0.1:{r.web_port}"
	q = urllib.request.Request(b + "/api/method/login", json.dumps({"usr": os.environ.get("OFFLINE_TEST_USER", "cashier@lab.test"), "pwd": os.environ.get("OFFLINE_TEST_PASSWORD", "Lab-pass-9041!")}).encode(), {"Content-Type": "application/json"})
	x = urllib.request.urlopen(q); say("local login", x.status, x.read()[:80]); c = x.headers.get_all("Set-Cookie"); sid = [v.split(";")[0] for v in c if v.startswith("sid=")][0]
	get = lambda p: urllib.request.urlopen(urllib.request.Request(b + p, headers={"Cookie": sid}))
	for p in ("/app", "/api/resource/Item?limit=2", "/assets/frappe/images/frappe-framework-logo.svg", "/api/method/offline_sync.client.status"): y = get(p); say(p, y.status, len(y.read()))
	time.sleep(12); say("status", get("/api/method/offline_sync.client.status").read()[:400]); say({n: p.poll() for n, p in r.processes.items()})
except Exception: traceback.print_exc()
finally: r.stop(); say("stopped")
