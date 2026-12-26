"""Creates one record in every DocType that accepts simple values, offline, then syncs them all."""
from lab import *
from collections import Counter
from frappe.utils import now
SKIP_MODULES = {"Core", "Custom", "Website", "Email", "Integrations", "Desk", "Offline Sync", "Printing", "Workflow", "Social", "ERPNext Integrations", "Flow", "Studio", "Automation"}
on(MAIN, "Administrator"); u = frappe.get_doc("User", "cashier@lab.test")
u.add_roles(*[r for r in frappe.get_all("Role", {"disabled": 0}, pluck="name") if r not in ("Administrator", "Guest", "All", "Desk User")]); frappe.cache.delete_keys("offline_blocked"); on(PC); sync(); on(PC)
if frappe.db.exists("Role", "Employee"): pass
def value(df, dt, depth):
	t = df.fieldtype
	if t in ("Data", "Small Text", "Text", "Long Text", "Text Editor", "Code"):
		return {"Email": "a@b.example", "Phone": "01000000000", "URL": "https://a.example"}.get(df.options) or f"T {dt[:20]} {depth}"
	if t in ("Int", "Float", "Currency", "Percent"): return 1
	if t == "Date": return nowdate()
	if t == "Datetime": return now()
	if t == "Time": return "10:00:00"
	if t == "Select": return next((o for o in (df.options or "").split("\n") if o), None)
	if t == "Link": return frappe.db.get_value(df.options, {"is_group": 0} if frappe.get_meta(df.options).has_field("is_group") else {}, "name") if not frappe.get_meta(df.options).issingle else None
	if t == "Dynamic Link": return "Walk In"
	if t == "Table" and depth < 1: return [fill(df.options, depth + 1)]
def fill(dt, depth=0):
	return {df.fieldname: v for df in frappe.get_meta(dt).fields if df.reqd and not df.default and (v := value(df, dt, depth)) is not None}
made, refused, start = [], Counter(), time.time()
custom = set(frappe.get_all("Module Def", {"app_name": ("in", ["tirehub", "pharmacy", "field_service", "booking_appointments"])}, pluck="name"))
rows = [r for r in frappe.get_all("DocType", {"istable": 0, "issingle": 0, "is_virtual": 0, "in_create": 0}, ["name", "module"], limit=0) if r.module not in SKIP_MODULES and config.syncable(r.name)]
rows.sort(key=lambda r: r.module in custom)
for r in rows:
	try:
		frappe.local.message_log = []; d = frappe.get_doc({"doctype": r.name, **fill(r.name)}); d.insert(); frappe.db.commit(); made.append((r.name, d.name, r.module in custom))
	except Exception as e: frappe.db.rollback(); refused[type(e).__name__] += 1
print(f"  {len(rows)} DocTypes tried, {len(made)} created on the PC ({sum(c for *_x, c in made)} from custom apps); rest need real data: {dict(refused)}; {time.time()-start:.0f}s")
x = sync(); bad = ops(status=("!=", "Synced")); print("  sync", x, f"{time.time()-start:.0f}s")
check("every created record accepted by main", not bad, [(b.action, b.ref_doctype, b.ref_name, b.status, b.error[:160]) for b in bad][:25])
diff = differences(); check("both databases identical", not diff, diff[:10])
finish()
