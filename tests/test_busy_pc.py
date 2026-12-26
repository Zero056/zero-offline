"""The user keeps saving while the PC syncs, over and over."""
import threading
from lab import *

with scenario("Saving while syncing"):
	on(PC); sync(); made, errors, stop, took = [], [], threading.Event(), []
	def work():
		frappe.init(PC, sites_path=".", force=True); frappe.connect(); patching.apply(); frappe.set_user("cashier@lab.test")
		for i in range(40):
			try:
				t0 = time.time(); d = frappe.get_doc(doctype="Customer", customer_name=f"Busy {i}", customer_type="Individual").insert(); frappe.db.commit()
				d.website = f"b{i}.test"; d.save(); frappe.db.commit(); made.append(d.name); took.append(time.time() - t0); time.sleep(0.05)
			except Exception as e: frappe.db.rollback(); errors.append(repr(e)[:200])
		frappe.destroy(); stop.set()
	t = threading.Thread(target=work); t.start(); seen = []
	while not stop.is_set(): seen.append(sync()["status"])
	t.join(); took.sort(); print(f'=== {len(seen)} syncs; two saves: median {took[len(took)//2]:.2f}s, worst {took[-1]:.2f}s'); seen += [sync()["status"], sync()["status"]]
	check("every sync ended well", set(seen) == {"ok"}, seen); check("no save was refused", not errors, errors[:3])
	check("saving stays quick", took[-1] < 3, took[-5:])
	check("nothing left behind", not ops(status=("!=", "Synced")), ops(status=("!=", "Synced"))[:3])
	on(MAIN, "Administrator"); check("all on main once, with the last change", frappe.db.count("Customer", {"name": ("in", made), "website": ("like", "b%")}) == len(made) == 40, len(made))
	diff = differences(); check("both databases identical", not diff, diff[:4])

finish()
