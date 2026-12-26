"""An app is installed on, and later removed from, a main site whose PCs are already in use."""
from lab import *
import subprocess, types

def main_site(code):
	"""In a program of its own, the way `bench` does it."""
	r = subprocess.run([sys.executable, "-c", f"import frappe\nfrappe.init('{MAIN}', sites_path='.'); frappe.connect(); frappe.set_user('Administrator')\nfrom frappe.installer import install_app, remove_app\n{code}\nfrappe.db.commit()"], capture_output=True, text=True)
	if r.returncode: raise RuntimeError(r.stdout[-300:] + r.stderr[-1500:])

def table(name): return frappe.db.table_exists(name, cached=False)

on(PC); sync(); before = differences()
with scenario("The program on this PC does not have the new app yet"):
	on(PC); early = invoice(qty=1)
	main_site("install_app('lab_visits')")
	real = sys.modules.pop("lab_visits", None); sys.modules["lab_visits"] = None
	r = sync()
	check("asks for the update", r["status"] == "update_needed" and "lab_visits" in r["error"], r)
	check("unsent work is kept", {o.status for o in ops(ref_name=early.name)} == {"Pending"}, ops(ref_name=early.name))
	check("nothing changed on the PC", not table("Lab Visit") and "lab_visits" not in frappe.conf.offline_apps)
	late = invoice(qty=2); check("work goes on meanwhile", late.docstatus == 1)
	sys.modules["lab_visits"] = types.SimpleNamespace(__version__="0.9.0", __path__=[])
	r = sync(); check("another version of the app is refused too", r["status"] == "update_needed" and not table("Lab Visit"), r)
	del sys.modules["lab_visits"]

with scenario("The updated program has the app"):
	r = sync(); check("syncs again by itself", r["status"] == "ok", r)
	on(PC)
	check("app list follows, in the same order", frappe.conf.offline_apps == frappe.get_installed_apps() and frappe.get_installed_apps()[-1] == "lab_visits", (frappe.conf.offline_apps, frappe.get_installed_apps()))
	check("waiting work was sent", {o.status for n in (early.name, late.name) for o in ops(ref_name=n)} == {"Synced"}, ops(ref_name=early.name))
	check("tables and changes are tracked", table("Lab Visit") and table("Lab Visit Line") and len(frappe.db.sql("SHOW TRIGGERS LIKE 'tabLab Visit%%'")) == 6)
	brought = frappe.get_all("Lab Visit", ["name", "place"])
	check("records the app brought along arrived", [b.place for b in brought] == ["Brought by the app"] and frappe.get_doc("Lab Visit", brought[0].name).lines[0].note == "first", brought)
	check("its field on Customer arrived", frappe.get_meta("Customer").has_field("visits_wanted") and frappe.db.has_column("Customer", "visits_wanted"))
	check("next sync has nothing to follow", sync()["status"] == "ok")

with scenario("Working offline with the new app"):
	on(PC); v = new(doctype="Lab Visit", place="Made offline", lines=[{"note": "a"}, {"note": "b"}]); v.submit(); frappe.db.commit()
	c = new(doctype="Customer", customer_name="Visited", customer_type="Individual"); check("the app's own rules run", c.visits_wanted == 1, c.visits_wanted)
	r = sync(); check("everything accepted", r["status"] == "ok" and not r["rejected"], (r, ops(ref_name=v.name)))
	on(MAIN, "Administrator"); m = frappe.get_doc("Lab Visit", v.name); check("complete on the main site", m.docstatus == 1 and [x.note for x in m.lines] == ["a", "b"] and CODE in m.name, m.as_dict())
	new(doctype="Lab Visit", place="Made on main"); on(PC); sync(); check("and back", frappe.db.exists("Lab Visit", {"place": "Made on main"}))
	left = [d for d in differences() if d not in before]; check("both sites are identical", not left, left[:6])

with scenario("The app is removed from the main site"):
	on(PC); lost = new(doctype="Lab Visit", place="Too late"); other = invoice(qty=1)
	main_site("remove_app('lab_visits', yes=True, no_backup=True, force=True)")
	r = sync(); on(PC)
	check("syncs on", r["status"] == "ok", r)
	check("app list follows", "lab_visits" not in frappe.conf.offline_apps and "lab_visits" not in frappe.get_installed_apps(), frappe.conf.offline_apps)
	check("other work was sent", {o.status for o in ops(ref_name=other.name)} == {"Synced"}, ops(ref_name=other.name))
	o = ops(ref_name=lost.name); check("work for the removed app is shown, not lost", [x.status for x in o] == ["Failed"] and table("Lab Visit") and frappe.db.sql("SELECT place FROM `tabLab Visit` WHERE name=%s", lost.name), o)
	check("daily work goes on", new(doctype="Customer", customer_name="After Removal", customer_type="Individual").name == "After Removal")
	client.discard(o[0].name); frappe.db.commit(); r = sync(); check("can be put aside", r["status"] == "ok" and not client.has_open_operations(), (r, ops(status="Failed")))

with scenario("The app comes back"):
	counters = lambda: dict(frappe.db.sql("SELECT name, current FROM tabSeries WHERE name NOT LIKE 'VIS%%'"))
	on(PC); had = counters(); kept = frappe.db.sql("SELECT COUNT(*) FROM tabSingles")[0][0]
	main_site("install_app('lab_visits')"); on(PC); r = sync(); on(PC)
	check("number counters and settings untouched", had and counters() == had and frappe.db.sql("SELECT COUNT(*) FROM tabSingles")[0][0] >= kept, (had, counters()))
	check("same again", r["status"] == "ok" and [p for p in frappe.get_all("Lab Visit", pluck="place")] == ["Brought by the app"], (r, frappe.get_all("Lab Visit", ["name", "place"])))
	left = [d for d in differences() if d not in before]; check("both sites are identical", not left, left[:6])
finish()
