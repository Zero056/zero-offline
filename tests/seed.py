"""Fills the test main site with a small company."""
import os
import frappe
from frappe.utils import nowdate

frappe.init(os.environ.get("LAB_MAIN", "main.test"), sites_path=".")
frappe.connect()
from offline_sync import patching
patching.apply()
frappe.set_user("Administrator")
from frappe.desk.page.setup_wizard.setup_wizard import setup_complete
if not frappe.db.exists("Company", "Lab Co"):
	year = nowdate()[:4]
	print(setup_complete({"language": "English", "country": "Egypt", "currency": "EGP", "timezone": "Africa/Cairo",
		"company_name": "Lab Co", "company_abbr": "LC", "chart_of_accounts": "Standard", "fy_start_date": f"{year}-01-01",
		"fy_end_date": f"{year}-12-31", "full_name": "Admin", "email": "admin@lab.test", "password": "admin"}))
	frappe.db.commit()
frappe.set_user("Administrator")
def make(**d):
	doc = frappe.get_doc(d)
	doc.insert()
	return doc
if not frappe.db.exists("User", "cashier@lab.test"):
	u = make(doctype="User", email="cashier@lab.test", first_name="Cashier", send_welcome_email=0, new_password="Lab-pass-9041!",
		roles=[{"role": r} for r in ("Offline User", "Sales User", "Accounts User", "Sales Master Manager", "Stock User", "Item Manager")])
if not frappe.db.exists("Item", "TIRE-1"):
	for i in range(1, 6):
		make(doctype="Item", item_code=f"TIRE-{i}", item_name=f"Tire {i}", item_group=frappe.db.get_value("Item Group", {"is_group": 0}), stock_uom="Nos", is_stock_item=1, standard_rate=1000 * i)
	wh = frappe.db.get_value("Warehouse", {"company": "Lab Co", "is_group": 0, "warehouse_name": "Stores"})
	se = make(doctype="Stock Entry", stock_entry_type="Material Receipt", company="Lab Co",
		items=[{"item_code": f"TIRE-{i}", "qty": 100, "t_warehouse": wh, "basic_rate": 500 * i} for i in range(1, 6)])
	se.submit()
if not frappe.db.exists("Customer", "Walk In"):
	make(doctype="Customer", customer_name="Walk In", customer_type="Individual")
frappe.db.commit()
print("company", frappe.get_all("Company", pluck="name"), "bins", frappe.get_all("Bin", ["item_code", "actual_qty"]), "gl", frappe.db.count("GL Entry"))
