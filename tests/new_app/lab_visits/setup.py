import frappe


def after_install():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	create_custom_fields({"Customer": [{"fieldname": "visits_wanted", "fieldtype": "Int", "label": "Visits Wanted", "insert_after": "customer_name"}]})
	frappe.get_doc(doctype="Lab Visit", place="Brought by the app", lines=[{"note": "first"}]).insert(ignore_permissions=True)


def count(doc, method=None):
	doc.visits_wanted = (doc.visits_wanted or 0) + 1
