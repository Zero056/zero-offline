"""Developer check: open many pages and run real transactions on the native Windows copy."""
import http.cookiejar, json, os, sys, time, traceback, urllib.error, urllib.parse, urllib.request
sys.path.insert(0, os.path.join(os.environ["OFFLINE_PROGRAM"], "app"))
import win_compat, runtime
r = runtime.Runtime(os.environ.get("OFFLINE_TEST_SITE", "http://127.0.0.1:8102")); t0 = time.time(); bad = 0
def trace(info):
	import html, re
	text = html.unescape(str(info[-1] if isinstance(info, tuple) else info).replace("\\n", "\n")); at = text.find("Traceback (most recent")
	return text[:400] if at < 0 else text[at:at + 6000].split("</pre>")[0][-900:]
def show(ok, name, info=""):
	global bad; bad += not ok; print("PASS" if ok else "FAIL", name, "" if ok else trace(info), flush=True)
try:
	r.start_base(); r.start_services(); b = f"http://127.0.0.1:{r.web_port}"; print(f"started in {time.time()-t0:.1f}s")
	o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())); token = ""
	def call(path, data=None):
		h = {"Content-Type": "application/json", "Accept": "application/json", "X-Frappe-CSRF-Token": token}
		try: x = o.open(urllib.request.Request(b + path, None if data is None else json.dumps(data).encode(), h), timeout=60); return x.status, x.read()
		except urllib.error.HTTPError as e: return e.code, e.read()
	def api(m, **d): s, x = call("/api/method/" + m, d); return s, (json.loads(x) if x[:1] == b"{" else x)
	show(call("/login")[0] == 200, "login page"); show(api("login", usr=os.environ.get("OFFLINE_TEST_USER", "cashier@lab.test"), pwd=os.environ.get("OFFLINE_TEST_PASSWORD", "Lab-pass-9041!"))[0] == 200, "sign in offline")
	s, desk = call("/desk"); s2, desk = (s, desk) if s == 200 else call("/app"); show(s2 == 200 and len(desk) > 20000, "desk", (s2, desk))
	import re; m = re.search(rb'csrf_token = "([0-9a-f]+)"', desk); token = m[1].decode() if m else ""
	files = sorted(set(re.findall(rb'(?:src|href)="(/assets/[^"?]+)', desk))); miss = [f for f in files if call(f.decode())[0] != 200]; show(files and not miss, f"{len(files)} scripts and styles", miss)
	for dt in os.environ.get("OFFLINE_TEST_FORMS", "Sales Invoice,Customer,Item,Stock Entry,TireHub Order,Pharmacy Prescription,Service Work Order,Service Booking,Offline Sync Operation").split(","):
		s, x = call("/api/method/frappe.desk.form.load.getdoctype?doctype=" + urllib.parse.quote(dt)); show(s == 200, "form " + dt, x)
	s, x = api("frappe.desk.query_report.run", report_name=os.environ.get("OFFLINE_TEST_REPORT", "Stock Balance"), ignore_prepared_report=True, filters={"company": os.environ.get("OFFLINE_TEST_COMPANY", "Lab Co"), "from_date": "2026-01-01", "to_date": "2026-12-31"}); show(s == 200 and x["message"].get("result"), "report", x)
	docs = json.loads(os.environ.get("OFFLINE_TEST_DOCS", "[]"))
	for d in docs:
		s, x = api("frappe.client.insert", doc=d); show(s == 200, "create " + d["doctype"], x)
	if not docs:
		s, x = api("frappe.client.insert", doc={"doctype": "Sales Invoice", "customer": "Walk In", "company": "Lab Co", "update_stock": 1, "letter_head": os.environ.get("OFFLINE_TEST_HEAD"), "items": [{"item_code": "TIRE-5", "qty": 1, "rate": 900, "warehouse": "Stores - LC"}] * int(os.environ.get("OFFLINE_TEST_LINES", 2))}); show(s == 200, "create invoice", x)
		if s == 200:
			d = x["message"]; print("  ", d["name"]); s, y = api("frappe.client.submit", doc=d); show(s == 200 and y["message"]["docstatus"] == 1, "submit invoice", y)
			s, y = call(f"/api/method/frappe.utils.print_format.download_pdf?doctype=Sales%20Invoice&name={d['name']}"); show(s == 200 and y[:4] == b"%PDF", "print to PDF", y); open(os.environ["OFFLINE_HOME"] + "/print.pdf", "wb").write(y)
			s, y = call(f"/printview?doctype=Sales%20Invoice&name={d['name']}"); show(s == 200 and b"Tire 5" in y, "print preview", y)
	s, x = api("offline_sync.client.sync_now"); show(s == 200 and x["message"]["status"] in ("ok", "busy"), "sync", x); time.sleep(3 if s == 200 else 0)
	s, x = api("offline_sync.client.status"); show(x["message"]["waiting"] == 0 and not x["message"]["review"], "nothing left waiting", x)
	show(all(p.poll() is None for p in r.processes.values()), "all services still running", {n: p.poll() for n, p in r.processes.items()})
except Exception: traceback.print_exc(); bad += 1
finally: r.stop()
print("problems:", bad)
