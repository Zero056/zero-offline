import contextlib, json, os, sys, time, traceback
import frappe, requests
from frappe.utils import nowdate, add_days, flt
from offline_sync import patching, client, changes, config
patching.apply()
MAIN, PC = os.environ.get("LAB_MAIN", "main.test"), os.environ.get("LAB_PC", "pc1.test")
frappe.init(PC, sites_path="."); CODE = f"-{frappe.conf.offline_device_code}-"; frappe.destroy()
results = []

def on(site, user="cashier@lab.test"):
	if getattr(frappe.local, "db", None):
		frappe.db.commit(); frappe.destroy()
	frappe.init(site, sites_path=".", force=True); frappe.connect(); frappe.set_user(user)

def check(name, ok, info=""):
	results.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   -> {info}"), flush=True)

@contextlib.contextmanager
def scenario(name):
	print(f"--- {name}", flush=True)
	try: yield
	except Exception: check(name + " crashed", False, traceback.format_exc()[-1800:])

def sync():
	user = frappe.session.user; frappe.set_user("Administrator"); r = client.sync(); frappe.set_user(user); return r

def ops(**f):
	return frappe.get_all("Offline Sync Operation", filters=f, fields=["name", "action", "ref_doctype", "ref_name", "status", "error", "details"], order_by="name", limit=0)

def new(**d):
	doc = frappe.get_doc(d); doc.insert(); frappe.db.commit(); return doc

def invoice(customer="Walk In", item="TIRE-1", qty=2, submit=True, **k):
	wh = frappe.db.get_value("Warehouse", {"warehouse_name": "Stores"})
	d = new(doctype="Sales Invoice", customer=customer, company="Lab Co", update_stock=1, items=[{"item_code": item, "qty": qty, "rate": 1000, "warehouse": wh}], **k)
	if submit: d.submit(); frappe.db.commit()
	return d

def differences():
	"""Compare every synced table on both sites, row by row and column by column."""
	def dump(site):
		on(site, "Administrator"); out = {}
		for dt in changes.tracked_doctypes():
			n = frappe.db.sql(f"SELECT * FROM `tab{dt}`", as_dict=True)
			if n: out[dt] = {str(r.name): {k: str(v) for k, v in r.items()} for r in n}
		return out
	on(MAIN, "cashier@lab.test"); from offline_sync.api import blocked_doctypes, SECRET_COLUMNS
	blocked = blocked_doctypes("cashier@lab.test"); a, b, out = dump(MAIN), dump(PC), []
	for dt in sorted(a.keys() | b.keys()):
		if dt in blocked: continue
		x, y = a.get(dt, {}), b.get(dt, {})
		for n in x.keys() | y.keys():
			if (x.get(n) or y.get(n)).get("parenttype") in blocked: continue
			if n not in x or n not in y: out.append((dt, n, "only on " + ("main" if n in x else "pc"))); continue
			d = {k: (x[n][k], y[n].get(k)) for k in x[n] if x[n][k] != y[n].get(k) and k not in SECRET_COLUMNS.get(dt, ()) and k not in config.NOISE}
			if d: out.append((dt, n, d))
	return out

def finish():
	print(f"{sum(results)}/{len(results)} passed"); sys.exit(0 if all(results) else 1)
