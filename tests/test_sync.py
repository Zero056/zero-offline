from lab import *

with scenario("Setup changed on main reaches the PC"):
	on(MAIN, "Administrator"); wh = frappe.db.get_value("Warehouse", {"warehouse_name": "Stores"})
	se = frappe.get_doc(doctype="Stock Entry", stock_entry_type="Material Receipt", company="Lab Co", set_posting_time=1, posting_date=add_days(nowdate(), -5), items=[{"item_code": "TIRE-1", "qty": 100, "t_warehouse": wh, "basic_rate": 500}]); se.insert(); se.submit()
	frappe.get_doc("User", "cashier@lab.test").add_roles("Accounts Manager")
	on(PC); sync(); check("new stock and new role arrive", frappe.db.get_value("Bin", {"item_code": "TIRE-1"}, "actual_qty") == 200 and "Accounts Manager" in frappe.get_roles())

with scenario("A full day offline"):
	on(PC); real = frappe.conf.offline_main_url; frappe.conf.offline_main_url = "http://127.0.0.1:9"
	yesterday = add_days(nowdate(), -1)
	cust = new(doctype="Customer", customer_name="Ahmed Offline", customer_type="Individual")
	si = invoice(cust.name, set_posting_time=1, posting_date=yesterday, due_date=nowdate())
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
	pe = get_payment_entry("Sales Invoice", si.name); pe.reference_no = "1"; pe.reference_date = nowdate(); pe.insert(); pe.submit(); frappe.db.commit()
	draft = invoice(submit=False)
	check("own number series", CODE in si.name and CODE in pe.name, (si.name, pe.name))
	check("stock and ledger work offline", frappe.db.get_value("Bin", {"item_code": "TIRE-1"}, "actual_qty") == 198 and frappe.db.count("GL Entry", {"voucher_no": si.name}) > 0)
	check("sync reports offline", sync()["status"] == "offline")
	check("actions kept in order", [o.action for o in ops(status="Pending")] == ["insert", "insert", "submit", "insert", "submit", "insert"], ops())

with scenario("Connection lost after the main site saved but before the PC heard back"):
	on(PC); original, hits = client.Remote.call, []
	def flaky(self, method, **d):
		r = original(self, method, **d)
		if method == "push" and len(hits) < 2: hits.append(1); raise requests.ConnectionError("cut")
		return r
	client.Remote.call = flaky
	first, second, third = sync(), sync(), sync(); client.Remote.call = original
	check("recovers after two cuts", [first["status"], second["status"], third["status"]] == ["offline", "offline", "ok"], (first, second, third))
	check("everything accepted", not ops(status=("!=", "Synced")), ops(status=("!=", "Synced")))
	on(MAIN, "Administrator")
	check("nothing posted twice", frappe.db.count("Customer", {"customer_name": "Ahmed Offline"}) == 1 and frappe.db.count("Sales Invoice") == 2 and frappe.db.count("Payment Entry") == 1)
	m = frappe.get_doc("Sales Invoice", si.name)
	check("same number, paid, right user and date", m.status == "Paid" and m.owner == "cashier@lab.test" and str(m.posting_date) == yesterday, (m.status, m.owner, m.posting_date))
	check("main stock correct", frappe.db.get_value("Bin", {"item_code": "TIRE-1"}, "actual_qty") == 198)
	d, c = frappe.db.sql("select sum(debit), sum(credit) from `tabGL Entry` where is_cancelled=0")[0]
	check("main ledger balanced", flt(d) == flt(c) and d > 0)
	diff = differences(); check("both databases identical", not diff, diff[:6])

with scenario("A form left open during sync can still be saved"):
	on(PC); d = frappe.get_doc("Sales Invoice", draft.name); sync(); d.remarks = "after sync"; d.save(); frappe.db.commit()
	check("saved", True); check("synced", sync()["pushed"] == 1)

with scenario("Two people change the same customer"):
	on(MAIN, "Administrator"); c = frappe.get_doc("Customer", "Walk In"); c.website = "main.example"; c.save()
	on(PC); c = frappe.get_doc("Customer", "Walk In"); c.customer_details = "from pc"; c.save(); frappe.db.commit()
	r = sync(); c = frappe.db.get_value("Customer", "Walk In", ["website", "customer_details"], as_dict=True)
	check("different fields merge", r["pushed"] == 1 and c.website == "main.example" and c.customer_details == "from pc", (r, c))
	on(MAIN, "Administrator"); c = frappe.get_doc("Customer", "Walk In"); c.customer_details = "main wins?"; c.save()
	on(PC); c = frappe.get_doc("Customer", "Walk In"); c.customer_details = "pc wins?"; c.save(); frappe.db.commit(); sync()
	o = ops(status="Conflict")
	check("same field asks a person", len(o) == 1 and "pc wins?" in (o[0].details or ""), ops(ref_name="Walk In"))
	check("local value kept meanwhile", frappe.db.get_value("Customer", "Walk In", "customer_details") == "pc wins?")
	client.retry(o[0].name, keep_mine=True); frappe.db.commit(); sync()
	on(MAIN, "Administrator"); check("'keep mine' reaches main", frappe.db.get_value("Customer", "Walk In", "customer_details") == "pc wins?")

with scenario("Main site rejects a sale"):
	on(MAIN, "Administrator"); frappe.get_doc(doctype="Customer", customer_name="Blocked", customer_type="Individual").insert(); on(PC); sync()
	on(MAIN, "Administrator"); c = frappe.get_doc("Customer", "Blocked"); c.disabled = 1; c.save()
	on(PC); s = invoice("Blocked", "TIRE-2", 3); r = sync(); bad = ops(status="Failed")
	check("rejected with a reason, not lost", len(bad) == 1 and "disabled" in bad[0].error.lower() and frappe.db.exists("Sales Invoice", s.name), bad)
	check("later step on it waits", ops(ref_name=s.name, action="submit")[0].status == "Pending")
	other = invoice(item="TIRE-3"); check("other work still syncs", sync()["pushed"] == 2)
	client.discard(bad[0].name); frappe.db.commit(); sync()
	check("discard undoes stock and ledger", not frappe.db.exists("Sales Invoice", s.name) and not frappe.db.count("GL Entry", {"voucher_no": s.name}) and frappe.db.get_value("Bin", {"item_code": "TIRE-2"}, "actual_qty") == 100)

with scenario("Rejected record corrected on the PC"):
	on(MAIN, "Administrator"); frappe.get_doc(doctype="Property Setter", doctype_or_field="DocField", doc_type="Customer", field_name="website", property="reqd", value="1", property_type="Check").insert()
	on(PC); c = new(doctype="Customer", customer_name="Needs Site", customer_type="Individual"); sync()
	check("rejected first", ops(ref_name="Needs Site")[0].status == "Failed", ops(ref_name="Needs Site"))
	c.reload(); c.website = "ok.example"; c.save(); frappe.db.commit(); sync()
	on(MAIN, "Administrator"); check("accepted after correction", frappe.db.get_value("Customer", "Needs Site", "website") == "ok.example")

with scenario("Cancel, delete, rename"):
	on(PC); s = frappe.get_doc("Sales Invoice", other.name); s.cancel(); frappe.db.commit()
	frappe.delete_doc("Sales Invoice", draft.name); frappe.rename_doc("Customer", "Needs Site", "Renamed Site"); frappe.db.commit(); r = sync()
	on(MAIN, "Administrator")
	check("cancelled on main", frappe.db.get_value("Sales Invoice", other.name, "docstatus") == 2 and frappe.db.get_value("Bin", {"item_code": "TIRE-3"}, "actual_qty") == 100, r)
	check("deleted on main", not frappe.db.exists("Sales Invoice", draft.name)); check("renamed on main", frappe.db.exists("Customer", "Renamed Site"))

with scenario("Changes made on main, including raw SQL and new fields"):
	on(MAIN, "Administrator"); frappe.db.sql("update `tabItem` set description='raw sql' where name='TIRE-5'")
	frappe.get_doc(doctype="Custom Field", dt="Customer", fieldname="loyalty_no", label="Loyalty", fieldtype="Data").insert()
	frappe.db.set_value("Customer", "Walk In", "loyalty_no", "77"); on(PC); sync()
	check("raw SQL arrives", frappe.db.get_value("Item", "TIRE-5", "description") == "raw sql")
	check("new field and its value arrive", frappe.db.get_value("Customer", "Walk In", "loyalty_no") == "77")

diff = differences(); check("both databases identical at the end", not diff, diff[:8])
finish()
