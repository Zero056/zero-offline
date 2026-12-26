"""A user's permissions change on the main site."""
from lab import *

def access(add):
	on(MAIN, "Administrator"); u = frappe.get_doc("User", "cashier@lab.test"); (u.add_roles if add else u.remove_roles)(ROLE); frappe.db.commit(); frappe.cache().delete_keys("offline_blocked"); on(PC); r = sync(); on(PC); return r

on(MAIN, "Administrator"); from offline_sync.api import blocked_doctypes
check("test uses a blocked type", "Blanket Order" in blocked_doctypes("cashier@lab.test"))
ROLE = next(p.role for p in frappe.get_meta("Blanket Order").permissions if p.read and p.create and p.role not in frappe.get_roles("cashier@lab.test")); print("===", ROLE)
with scenario("Access given later brings the older records"):
	on(MAIN, "Administrator"); po = frappe.get_doc(doctype="Blanket Order", blanket_order_type="Selling", customer="Walk In", company="Lab Co", from_date=nowdate(), to_date=add_days(nowdate(), 30), items=[{"item_code": "TIRE-1", "qty": 3, "rate": 10}]).insert(); po.submit(); frappe.db.commit()
	on(PC); sync(); check("record not on the PC before", not frappe.db.exists("Blanket Order", po.name) and not frappe.db.exists("Blanket Order Item", {"parent": po.name}))
	r = access(True); on(MAIN, "Administrator"); check("access given on main", "Blanket Order" not in blocked_doctypes("cashier@lab.test")); on(PC); check("record and its lines arrive", r["status"] == "ok" and frappe.db.exists("Blanket Order", po.name) and len(frappe.get_doc("Blanket Order", po.name).items) == 1, r)
	diff = differences(); check("both databases identical", not diff, diff[:5])
with scenario("Access taken away removes them"):
	url = frappe.conf.offline_main_url; on(PC); frappe.conf.offline_main_url = "http://127.0.0.1:9"
	mine = frappe.copy_doc(frappe.get_doc("Blanket Order", po.name)); mine.insert(); frappe.db.commit(); frappe.conf.offline_main_url = url
	r = access(False); left = ops(ref_doctype="Blanket Order", status=("!=", "Synced"))
	check("unsent record is kept for review, not lost", frappe.db.exists("Blanket Order", mine.name) and len(left) == 1, (r, left))
	client.discard(left[0].name) if left else None; frappe.db.commit(); sync(); on(PC)
	check("then the records are gone", not frappe.db.count("Blanket Order") and not frappe.db.count("Blanket Order Item"), frappe.db.count("Blanket Order"))
	check("nothing was deleted on main", (on(MAIN, "Administrator"), frappe.db.exists("Blanket Order", po.name))[1])
with scenario("From seeing everything to seeing less"):
	on(PC); changes.set_state("blocked", "[]"); frappe.db.commit(); sync(); on(PC)
	check("the limits are applied", not frappe.db.count("Blanket Order") and "Blanket Order" in json.loads(changes.get_state("blocked")))
finish()
