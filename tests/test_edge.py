from lab import *
import os, signal, subprocess

def child(code):
	return subprocess.run([sys.executable, "-c", "from lab import *\non(PC)\n" + code], capture_output=True, text=True)
def bin_qty(item): return frappe.db.get_value("Bin", {"item_code": item}, "actual_qty")

with scenario("Stock shortage: both sides sold the same units"):
	on(PC); s = invoice(item="TIRE-4", qty=80)
	on(MAIN, "Administrator"); invoice(item="TIRE-4", qty=50)
	on(PC); sync(); bad = ops(ref_name=s.name, status="Failed")
	check("shortage reported, sale kept on PC", len(bad) == 1 and bad[0].action == "submit" and "needed in" in bad[0].error and frappe.db.get_value("Sales Invoice", s.name, "docstatus") == 1, ops(ref_name=s.name))
	on(MAIN, "Administrator"); wh = frappe.db.get_value("Warehouse", {"warehouse_name": "Stores"})
	check("main waits with a draft", frappe.db.get_value("Sales Invoice", s.name, "docstatus") == 0)
	se = frappe.get_doc(doctype="Stock Entry", stock_entry_type="Material Receipt", company="Lab Co", set_posting_time=1, posting_date=add_days(nowdate(), -1), items=[{"item_code": "TIRE-4", "qty": 100, "t_warehouse": wh, "basic_rate": 2000}]); se.insert(); se.submit()
	on(PC); client.retry(bad[0].name); frappe.db.commit(); sync()
	check("after restocking, 'try again' completes it", not ops(ref_name=s.name, status="Failed") and bin_qty("TIRE-4") == 70, (ops(ref_name=s.name), bin_qty("TIRE-4")))

with scenario("Same customer created on both sides"):
	on(MAIN, "Administrator"); new(doctype="Customer", customer_name="Twin", customer_type="Individual", website="a.example"); new(doctype="Customer", customer_name="Same", customer_type="Individual")
	on(PC); new(doctype="Customer", customer_name="Twin", customer_type="Individual", website="b.example"); new(doctype="Customer", customer_name="Same", customer_type="Individual")
	i = invoice("Twin"); sync(); o = ops(ref_doctype="Customer", ref_name="Twin")
	check("clash shown with both values", o[0].status == "Conflict" and "a.example" in o[0].details, o)
	check("identical twin accepted silently", ops(ref_doctype="Customer", ref_name="Same")[0].status == "Synced", ops(ref_name="Same"))
	check("invoice for that customer still goes through", {x.status for x in ops(ref_name=i.name)} == {"Synced"}, ops(ref_name=i.name))
	client.discard(o[0].name); frappe.db.commit(); sync(); check("main version taken", frappe.db.get_value("Customer", "Twin", "website") == "a.example")

with scenario("Program killed in the middle of an action"):
	on(PC); d = invoice(item="TIRE-5", qty=4, submit=False); before = len(ops())
	r = child(f"""
import os, erpnext.accounts.doctype.sales_invoice.sales_invoice as m
o = m.SalesInvoice.on_submit
def f(self): o(self); os.kill(os.getpid(), 9)
m.SalesInvoice.on_submit = f
frappe.get_doc('Sales Invoice', '{d.name}').submit()""")
	time.sleep(1); on(PC)
	check("it really was killed", r.returncode == -signal.SIGKILL, (r.returncode, r.stderr[-300:]))
	check("nothing half saved", frappe.db.get_value("Sales Invoice", d.name, "docstatus") == 0 and not frappe.db.count("GL Entry", {"voucher_no": d.name}) and len(ops()) == before and bin_qty("TIRE-5") == 100)
	d.reload(); d.submit(); frappe.db.commit()
	r = child("""
import os
o = client.Remote.call
def f(self, m, **k):
	r = o(self, m, **k)
	if m == 'push': os.kill(os.getpid(), 9)
	return r
client.Remote.call = f
sync()""")
	time.sleep(1); on(PC); x = sync()
	check("killed mid-sync, next sync completes", r.returncode == -signal.SIGKILL and x["status"] == "ok" and not ops(status="Pending"), (r.returncode, x))
	on(MAIN, "Administrator"); check("posted once on main", bin_qty("TIRE-5") == 96, bin_qty("TIRE-5"))

with scenario("Direct database writes on the PC"):
	on(PC); frappe.db.set_value("Item", "TIRE-2", "description", "set directly"); frappe.db.commit(); sync()
	on(MAIN, "Administrator"); check("db.set_value reaches main", frappe.db.get_value("Item", "TIRE-2", "description") == "set directly")
	on(PC); frappe.db.sql("update tabItem set description='raw on pc' where name='TIRE-3'"); frappe.db.commit(); sync()
	check("raw SQL is not lost silently", len(ops(status="Local Copy", ref_name="TIRE-3")) == 1, ops(ref_name="TIRE-3"))

with scenario("Attachment"):
	on(PC); f = new(doctype="File", file_name="photo.txt", content=b"hello", attached_to_doctype="Customer", attached_to_name="Walk In", is_private=1); sync()
	on(MAIN, "Administrator"); m = frappe.get_doc("File", f.name); check("file content arrives", m.get_content() in (b"hello", "hello") and CODE in m.file_url, m.file_url)

diff = differences(); check("both databases identical", not diff, diff[:8])
with scenario("Invoice that picks up an advance payment by itself"):
	on(MAIN, "Administrator"); company = frappe.get_doc("Company", "Lab Co"); new(doctype="Customer", customer_name="Prepaid", customer_type="Individual")
	cash = frappe.db.get_value("Account", {"company": "Lab Co", "account_type": "Cash", "is_group": 0}) or company.default_cash_account
	pay = frappe.get_doc(doctype="Payment Entry", payment_type="Receive", party_type="Customer", party="Prepaid", company="Lab Co", posting_date=nowdate(), paid_from=company.default_receivable_account, paid_to=cash, paid_amount=700, received_amount=700, source_exchange_rate=1, target_exchange_rate=1, reference_no="1", reference_date=nowdate()); pay.insert(); pay.submit(); frappe.db.commit()
	on(PC); sync(); i = invoice("Prepaid", item="TIRE-1", qty=1, submit=False, allocate_advances_automatically=1)
	rows = lambda: frappe.db.sql("SELECT name, reference_name, allocated_amount FROM `tabSales Invoice Advance` WHERE parent = %s", i.name)
	check("advance found offline", len(rows()) == 1 and rows()[0][1] == pay.name, rows())
	i = frappe.get_doc("Sales Invoice", i.name); i.submit(); frappe.db.commit(); mine = rows(); sync()
	check("submitted on the main site", {o.status for o in ops(ref_name=i.name)} == {"Synced"}, ops(ref_name=i.name)); after = rows()
	on(MAIN, "Administrator"); check("one advance row, the same on both sides", len(mine) == 1 and mine == after == rows() and frappe.db.get_value("Payment Entry", pay.name, "unallocated_amount") == 0, (mine, after, rows()))
finish()
