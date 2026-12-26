"""Role of this site, and what is never synced."""

import frappe

MAIN = "main"
CLIENT = "client"
PROTOCOL = 1

# Machine-local or purely technical records. They are neither captured nor sent.
EXCLUDED = frozenset(
	"""Access Log|Activity Log|API Request Log|Background Task|Changelog Feed|Console Log|Data Import Log
Deleted Document|Document Share Key|Email Account|Email Queue|Email Queue Recipient|Email Rule|Error Log
Installed Application|Installed Applications|Integration Request|Logs To Clear|Log Settings|OAuth Authorization Code
OAuth Bearer Token|OAuth Client|Connected App|Token Cache|Social Login Key|Webhook|Webhook Data|Webhook Header
Webhook Request Log|Patch Log|Permission Log|Prepared Report|Push Notification Settings|Recorder|Recorder Query
Route History|RQ Job|RQ Worker|Scheduled Job Log|Scheduled Job Type|Scheduler Event|Sessions|SMS Log|SMS Settings
System Health Report|Transaction Log|Unhandled Email|View Log|Offline Device|Offline Device User
Offline Sync Operation|Web Page View|Package Release|Package Import|User Session Display|S3 Backup Settings
Dropbox Settings|Google Settings|LDAP Settings|Series""".replace("\n", "|").split("|")
)

# Rows of these change the database structure, so they are applied first.
SCHEMA = ("DocType", "DocField", "DocPerm", "Custom Field", "Property Setter", "Custom DocPerm")

# Bookkeeping fields: a difference here is never a user conflict.
# Each site keeps its own: when a user was last seen, which tours were shown.
NOISE = frozenset("last_active last_login last_ip login_after login_before last_known_versions onboarding_status".split())
TECHNICAL_FIELDS = frozenset(
	"""name owner creation modified modified_by docstatus idx doctype parent parentfield parenttype
	_user_tags _comments _assign _liked_by _seen __islocal __unsaved __onload __last_sync_on""".split()
)


def role() -> str | None:
	return frappe.conf.get("offline_sync_role")


def is_client() -> bool:
	return role() == CLIENT


def is_main() -> bool:
	return role() == MAIN


def device_code() -> str:
	return frappe.conf.get("offline_device_code") or ""


def syncable(doctype: str) -> bool:
	if not doctype or doctype in EXCLUDED:
		return False
	try:
		meta = frappe.get_meta(doctype)
	except frappe.DoesNotExistError:
		return False
	return not meta.get("is_virtual")


def app_versions() -> dict:
	# On a PC the list is fixed at setup, before its database holds anything.
	apps = frappe.conf.get("offline_apps") or frappe.get_installed_apps()
	return {app: str(getattr(frappe.get_module(app), "__version__", "")) for app in apps}
