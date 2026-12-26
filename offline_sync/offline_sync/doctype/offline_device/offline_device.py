import hashlib
import hmac

import frappe
from frappe.model.document import Document


class OfflineDevice(Document):
	def allowed_users(self):
		return {self.user, *(row.user for row in self.users)}

	def check_token(self, token):
		return hmac.compare_digest(self.token_hash or "", hash_token(token))


def hash_token(token):
	return hashlib.sha256(token.encode()).hexdigest()
