import frappe
from frappe.model.document import Document


class LabVisit(Document):
	def before_submit(self):
		if not self.lines:
			frappe.throw("A visit needs a line")
