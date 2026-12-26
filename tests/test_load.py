"""25 PCs come back online in the same second, each with 12 waiting sales actions."""
from lab import *
import threading, statistics
from offline_sync.offline_sync.doctype.offline_device.offline_device import hash_token
PCS, SALES = 25, 4
on(MAIN, "Administrator"); wh = frappe.db.get_value("Warehouse", {"warehouse_name": "Stores"}); frappe.db.set_global("x", 1)
for n in range(101, 101 + PCS):
	frappe.get_doc(doctype="Offline Device", device_code=f"D{n}", device_number=n, device_name=f"pc{n}", user="cashier@lab.test", enabled=1, token_hash=hash_token(f"t{n}")).insert()
se = frappe.get_doc(doctype="Stock Entry", stock_entry_type="Material Receipt", company="Lab Co", set_posting_time=1, posting_date=add_days(nowdate(), -2), items=[{"item_code": "TIRE-1", "qty": 500, "t_warehouse": wh, "basic_rate": 500}]); se.insert(); se.submit()
frappe.db.commit(); before = frappe.db.get_value("Bin", {"item_code": "TIRE-1"}, "actual_qty"); apps = json.dumps(config.app_versions()); prefix = f"ACC-SINV-{nowdate()[:4]}"
# Take real captured operations from the PC as the pattern.
on(PC); sync(); s = invoice(qty=1); pattern = [json.loads(p) for p in frappe.get_all("Offline Sync Operation", {"ref_name": s.name}, pluck="payload", order_by="name")]
cust = new(doctype="Customer", customer_name="Load X", customer_type="Individual"); cp = json.loads(frappe.get_all("Offline Sync Operation", {"ref_name": cust.name}, pluck="payload")[0])
URL = os.environ.get("LAB_URL", "http://127.0.0.1:8102") + "/api/method/"; waits, errors, times, stop = [0], [], [], threading.Event()
def pc(n):
	http = requests.Session(); http.headers.update({"Host": MAIN, "X-Offline-Device": f"D{n}:t{n}", "X-Offline-Apps": apps})
	def call(m, **d):
		for _ in range(400):
			r = http.post(URL + "offline_sync.api." + m, json=d, timeout=60)
			if r.status_code != 200: errors.append((r.status_code, r.text[-200:])); return None
			a = r.json()["message"]
			if isinstance(a, dict) and "offline_wait" in a: waits[0] += 1; time.sleep(a["offline_wait"]); continue
			return a
	def op(action, dt, name, p, fix):
		o = {"op_id": f"{n}-{name}-{action}", "user": "cashier@lab.test", "action": action, "ref_doctype": dt, "ref_name": name, "op_time": str(frappe_now), "elevated": 0, "payload": json.loads(fix(json.dumps(p)))}
		for _ in range(20):
			a = call("push", ops=[o])
			if a is None: return
			if a[0]["status"] != "Pending": break
		if a[0]["status"] != "Synced": errors.append(a[0])
		if _ == 0 and n % 5 == 0: call("push", ops=[o])  # some PCs send twice, as after a cut
	try:
		for i in range(SALES):
			c, inv = f"Load {n}-{i}", f"{prefix}-D{n}-{i:05d}"
			op("insert", "Customer", c, cp, lambda t: t.replace("Load X", c))
			fix = lambda t: t.replace(s.name, inv).replace(s.items[0].name, f"r{n}x{i}").replace(s.payment_schedule[0].name, f"p{n}x{i}")
			op("insert", "Sales Invoice", inv, {**pattern[0], "names": []}, fix); op("submit", "Sales Invoice", inv, {**pattern[1], "names": []}, fix)
		call("pull", cursor=0)
	except Exception as e: errors.append(repr(e)[:300])
def visitor():
	while not stop.is_set():
		t = time.time(); r = requests.get(URL + "ping", headers={"Host": MAIN}, timeout=60); times.append(time.time() - t)
		if r.status_code != 200: errors.append(("ping", r.status_code))
		time.sleep(0.2)
frappe_now = frappe.utils.now(); t0 = time.time(); v = threading.Thread(target=visitor); v.start(); ts = [threading.Thread(target=pc, args=(n,)) for n in range(101, 101 + PCS)]
[t.start() for t in ts]; [t.join() for t in ts]; stop.set(); v.join(); took = time.time() - t0
print(f"  {PCS * SALES * 3} actions in {took:.0f}s, told to wait {waits[0]} times; other visitors waited {statistics.median(times)*1000:.0f} ms typically, {max(times)*1000:.0f} ms at worst")
check("no errors, nothing rejected", not errors, errors[:4])
on(MAIN, "Administrator")
check("every sale posted exactly once", frappe.db.count("Sales Invoice", {"name": ("like", f"{prefix}-D1%-%"), "docstatus": 1}) == PCS * SALES, frappe.db.count("Sales Invoice", {"docstatus": 1}))
check("stock exact", frappe.db.get_value("Bin", {"item_code": "TIRE-1"}, "actual_qty") == before - PCS * SALES, (before, frappe.db.get_value("Bin", {"item_code": "TIRE-1"}, "actual_qty")))
d, c = frappe.db.sql("select sum(debit), sum(credit) from `tabGL Entry` where is_cancelled=0")[0]; check("ledger balanced", abs(flt(d) - flt(c)) < 0.01, (d, c))
finish()
