import frappe

from offline_sync import changes, config

ROLE = "Offline User"


def setup():
	if not frappe.db.exists("Role", ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 1}).insert(
			ignore_permissions=True
		)
	_workspace_block()
	changes.create_tables()
	# Without a role the app stays passive: no triggers, no patches.
	if config.role():
		# Until a PC is registered nobody needs a log: every first download is a full copy.
		changes.ensure_triggers(log_new=config.is_main() and bool(frappe.db.count("Offline Device")))


def after_app_install(app_name=None):
	"""Another app was installed on this site: its tables are synced too."""
	if config.role() and app_name != "offline_sync":
		setup()


def _workspace_block():
	from offline_sync import desktop_block

	name = "Offline Desktop"
	block = frappe.get_doc("Custom HTML Block", name) if frappe.db.exists("Custom HTML Block", name) else frappe.new_doc("Custom HTML Block")
	block.update({"html": desktop_block.HTML, "style": desktop_block.STYLE, "script": desktop_block.SCRIPT, "private": 0})
	if block.is_new():
		block.name = name
		block.flags.name_set = True
	block.save(ignore_permissions=True)


def enable_main():
	"""Turn this site into the main site that desktop installations sync with."""
	from frappe.installer import update_site_config

	update_site_config("offline_sync_role", config.MAIN)
	frappe.local.conf.offline_sync_role = config.MAIN
	setup()
	frappe.db.commit()


def teardown():
	changes.drop_triggers()
	for doctype, name in (("Custom HTML Block", "Offline Desktop"), ("Dock", "offline_sync"), ("Sidebar", "Offline Sync")):
		if frappe.db.table_exists(doctype):
			frappe.db.delete(doctype, {"name": name})
	if frappe.db.table_exists("Dock Item"):
		frappe.db.delete("Dock Item", {"parent": "offline_sync"})
	for table in (changes.RAW, changes.LOG, changes.STATE):
		frappe.db.sql_ddl(f"DROP TABLE IF EXISTS `{table}`")


def publish_desktop(path, version):
	"""Puts an installer behind the download button.

	bench --site <site> execute offline_sync.install.publish_desktop --kwargs "{'path': '/path/Offline-Setup-v16-0.1.0.exe', 'version': '0.1.0'}"
	"""
	import json
	import os
	import shutil

	folder = frappe.get_site_path("private", "offline_desktop")
	os.makedirs(folder, exist_ok=True)
	name = os.path.basename(path)
	shutil.copyfile(path, os.path.join(folder, name))
	with open(os.path.join(folder, "latest.json"), "w") as f:
		json.dump({"version": version, "file": name}, f)
	for old in os.listdir(folder):
		if old.endswith(".exe") and old != name:
			os.remove(os.path.join(folder, old))
