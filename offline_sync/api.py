"""Endpoints of the main site. Every call after `register` carries the device's own key."""

import base64
import functools
import json
import os
import random

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, now_datetime

from offline_sync import changes, config, replay
from offline_sync.install import ROLE
from offline_sync.offline_sync.doctype.offline_device.offline_device import hash_token

PAGE = 1000
# Never leaves the main site.
SECRET_COLUMNS = {"User": ("api_key", "reset_password_key", "last_reset_password_key_generated_on")}


def device_call(fn):
	@functools.wraps(fn)
	def wrapper(*args, **kwargs):
		if not config.is_main():
			frappe.throw(_("Offline sync is not enabled on this site"))
		code, _sep, token = (frappe.get_request_header("X-Offline-Device") or "").partition(":")
		device = frappe.get_doc("Offline Device", code) if code and frappe.db.exists("Offline Device", code) else None
		if not device or not device.check_token(token):
			frappe.throw(_("Unknown device"), frappe.AuthenticationError)
		if not device.enabled or not frappe.db.get_value("User", device.user, "enabled"):
			frappe.throw(_("This device has been disabled"), frappe.AuthenticationError)
		frappe.local.offline_device = device
		kwargs.pop("cmd", None)
		return fn(*args, **kwargs)

	return wrapper


def queued(fn):
	"""A waiting line for sync work.

	When many PCs reconnect together, only a few are served at a time. The others are told to come
	back shortly, so they hold no web worker and no database connection while they wait."""

	@functools.wraps(fn)
	def wrapper(*args, **kwargs):
		slots = max(1, cint(frappe.conf.offline_sync_slots) or 3)
		start = random.randrange(slots)
		for i in range(slots):
			lock = f"{frappe.conf.db_name}:offline_slot_{(start + i) % slots}"
			if frappe.db.sql("SELECT GET_LOCK(%s, 0)", lock)[0][0]:
				try:
					return fn(*args, **kwargs)
				except replay.BUSY:
					frappe.db.rollback()  # nothing was accepted; the PC asks again
					break
				finally:
					frappe.db.sql("SELECT RELEASE_LOCK(%s)", lock)
		return {"offline_wait": round(random.uniform(0.5, 2.5), 2)}

	return wrapper


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=20, seconds=60 * 60)
def register(device_name: str):
	"""Called with a normal login. Returns the device key, which is shown only this once."""
	if not config.is_main():
		frappe.throw(_("Offline sync is not enabled on this site"))
	if frappe.session.user == "Guest" or not {ROLE, "System Manager"} & set(frappe.get_roles()):
		frappe.throw(_("Ask your administrator for the role {0}").format(ROLE), frappe.PermissionError)
	frappe.db.sql("SELECT GET_LOCK(CONCAT(DATABASE(), ':offline_register'), 10)")
	try:
		number = cint(frappe.db.sql("SELECT MAX(device_number) FROM `tabOffline Device`")[0][0]) + 1
		token = frappe.generate_hash(length=48)
		device = frappe.get_doc(
			{
				"doctype": "Offline Device",
				"device_code": f"D{number}",
				"device_number": number,
				"device_name": device_name[:140],
				"user": frappe.session.user,
				"enabled": 1,
				"token_hash": hash_token(token),
			}
		).insert(ignore_permissions=True)
		frappe.db.commit()
	finally:
		frappe.db.sql("SELECT RELEASE_LOCK(CONCAT(DATABASE(), ':offline_register'))")
	return {"device_code": device.name, "device_number": number, "token": token, "user": device.user,
		"apps": config.app_versions()}


def blocked_doctypes(user) -> set:
	"""Transactions and staff records this user may not open are not copied to the PC."""
	if user == "Administrator":
		return set()
	rows = frappe.get_all("DocType", filters={"istable": 0}, fields=["name", "module", "is_submittable"], limit=0)
	readable = set(frappe.permissions.get_doctypes_with_read()) if user == frappe.session.user else None
	if readable is None:
		previous = frappe.session.user
		try:
			frappe.set_user(user)
			readable = set(frappe.permissions.get_doctypes_with_read())
		finally:
			frappe.set_user(previous)
	private = {"HR", "Payroll"}
	return {
		r.name
		for r in rows
		if r.name not in readable and (r.is_submittable or r.module in private or r.name == "Employee")
	}


def _blocked():
	device = frappe.local.offline_device
	key = f"offline_blocked::{device.user}"
	cached = frappe.cache.get_value(key)
	if cached is None:
		cached = sorted(blocked_doctypes(device.user))
		frappe.cache.set_value(key, cached, expires_in_sec=300)
	return set(cached)


def _clean(doctype, rows, blocked):
	out = []
	for row in rows:
		if row.get("parenttype") in blocked:
			continue
		for column in SECRET_COLUMNS.get(doctype, ()):
			row.pop(column, None)
		out.append(row)
	return out


def _servable(doctype, blocked):
	return doctype not in config.EXCLUDED and doctype not in blocked


@frappe.whitelist(allow_guest=True, methods=["POST"])
@device_call
@queued
def manifest():
	blocked = _blocked()
	columns = {}
	for table, column in frappe.db.sql(
		"SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = DATABASE()"
	):
		columns.setdefault(table, []).append(column)
	doctypes = [d for d in changes.tracked_doctypes() if _servable(d, blocked)]
	return {
		"protocol": config.PROTOCOL,
		"apps": config.app_versions(),
		"seq": changes.publish(),
		"blocked": sorted(blocked),
		"doctypes": {d: sorted(columns[f"tab{d}"]) for d in doctypes},
		"filled": [d for d in doctypes if frappe.db.sql(f"SELECT 1 FROM `tab{d}` LIMIT 1")],
		"server_scripts": cint(frappe.conf.server_script_enabled),
	}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@device_call
@queued
def structure():
	"""The table definitions, so that a PC starts with exactly this site's structure.

	Installing every app again on the PC would be slower, and fails for apps that only work on a
	site that grew over time."""
	tables, sequences = [], []
	for name, kind in frappe.db.sql(
		"SELECT table_name, table_type FROM information_schema.tables WHERE table_schema = DATABASE()"
	):
		if kind == "SEQUENCE":
			sequences.append(name)
		elif kind == "BASE TABLE" and not name.startswith("__offline_"):
			tables.append(frappe.db.sql(f"SHOW CREATE TABLE `{name}`")[0][1])
	return {"tables": tables, "sequences": sequences, "tracked": [*changes.tracked_doctypes(), "Singles"]}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@device_call
@queued
def snapshot(doctype: str, after: str | int | None = None):
	"""One page of a table, for the first download."""
	blocked = _blocked()
	if doctype == "Singles":
		rows = frappe.db.sql("SELECT doctype, field, value FROM `tabSingles`", as_dict=True)
		return {"rows": [r for r in rows if _servable(r.doctype, blocked)], "next": None}
	if not _servable(doctype, blocked) or not frappe.db.exists("DocType", doctype):
		frappe.throw(_("Not available"), frappe.PermissionError)
	where, values = ("WHERE name > %s", (after,)) if after not in (None, "") else ("", ())
	rows = frappe.db.sql(f"SELECT * FROM `tab{doctype}` {where} ORDER BY name LIMIT {PAGE}", values, as_dict=True)
	last = rows[-1]["name"] if len(rows) == PAGE else None
	return {"rows": _clean(doctype, rows, blocked), "next": last}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@device_call
def logins():
	"""Password hashes of this device's own users, so they can sign in without internet."""
	users = sorted(frappe.local.offline_device.allowed_users())
	return frappe.db.sql(
		"""SELECT doctype, name, fieldname, password, encrypted FROM `__Auth`
		WHERE doctype = 'User' AND fieldname = 'password' AND name IN %(users)s""",
		{"users": users},
		as_dict=True,
	)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@device_call
@queued
def push(ops: list | str):
	device = frappe.local.offline_device
	_check_versions()
	ops = json.loads(ops) if isinstance(ops, str) else ops
	return [replay.process(op, device) for op in ops[:50]]


@frappe.whitelist(allow_guest=True, methods=["POST"])
@device_call
@queued
def pull(cursor: int):
	_check_versions()
	newest = changes.publish()
	log = frappe.db.sql(
		f"SELECT seq, dt, dn FROM `{changes.LOG}` WHERE seq > %s ORDER BY seq LIMIT {PAGE}", cint(cursor)
	)
	device = frappe.local.offline_device
	frappe.db.set_value("Offline Device", device.name, "last_sync", now_datetime(), update_modified=False)
	return {
		"items": _read([(dt, dn) for _seq, dt, dn in log]),
		"cursor": log[-1][0] if log else max(cint(cursor), newest),
		"more": len(log) == PAGE,
		"blocked": sorted(_blocked()),
	}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@device_call
@queued
def fetch(keys: list | str):
	keys = json.loads(keys) if isinstance(keys, str) else keys
	return _read([tuple(k) for k in keys[:PAGE]])


def _read(keys):
	"""Current rows for the given keys: [doctype, name, row or None if deleted]."""
	blocked, out, groups = _blocked(), [], {}
	for dt, dn in keys:
		groups.setdefault(dt, []).append(str(dn))
	known = set(changes.tracked_doctypes())
	for dt, names in groups.items():
		if dt == "Singles":
			for name in names:
				if _servable(name, blocked):
					out.append([dt, name, frappe.db.sql("SELECT doctype, field, value FROM `tabSingles` WHERE doctype = %s", name, as_dict=True)])
			continue
		if not _servable(dt, blocked):
			continue
		rows = {}
		if dt in known:
			found = frappe.db.sql(f"SELECT * FROM `tab{dt}` WHERE name IN %(names)s", {"names": names}, as_dict=True)
			rows = {str(r["name"]).lower(): r for r in found}
		for name in names:
			row = rows.get(name.lower())
			if row is None:
				out.append([dt, name, None])
			elif clean := _clean(dt, [row], blocked):
				out.append([dt, name, clean[0]])
	return out


@frappe.whitelist(allow_guest=True, methods=["POST"])
@device_call
def download(name: str):
	"""Content of one attachment, if the device's user may read it."""
	previous = frappe.session.user
	try:
		frappe.set_user(frappe.local.offline_device.user)
		doc = frappe.get_doc("File", name)
		doc.check_permission("read")
	finally:
		frappe.set_user(previous)
	path = os.path.realpath(doc.get_full_path())
	root = os.path.realpath(frappe.get_site_path())
	if doc.is_folder or doc.is_remote_file or not path.startswith(root + os.sep) or not os.path.exists(path):
		return None
	if os.path.getsize(path) > 25 * 1024 * 1024:
		return None
	with open(path, "rb") as f:
		return base64.b64encode(f.read()).decode()


@frappe.whitelist(allow_guest=True, methods=["POST"])
@device_call
def apps():
	"""The apps of this site in order, for a PC that found out its own list is no longer right."""
	return [[app, version] for app, version in config.app_versions().items()]


def _check_versions():
	"""Different code on both sides could give different results, so sync waits for the update."""
	theirs = json.loads(frappe.get_request_header("X-Offline-Apps") or "{}")
	ours = config.app_versions()
	if theirs != ours:
		old = [a for a in ours if theirs.get(a) != ours[a]]
		frappe.throw(_("Update needed before sync: {0}").format(", ".join(old) or "apps"), title="UpdateNeeded")


@frappe.whitelist(methods=["POST"])
def approve(name: str | int):
	"""An administrator lets through an action that skipped permission checks on the PC."""
	frappe.only_for("System Manager")
	op = frappe.get_doc("Offline Sync Operation", name)
	if not config.is_main() or op.status != "Needs Approval":
		frappe.throw(_("Nothing to approve"))
	data = {k: op.get(k) for k in ("op_id", "action", "ref_doctype", "ref_name", "user", "elevated", "force")}
	data.update(op_time=str(op.op_time), payload=json.loads(op.payload))
	return replay.process(data, frappe.get_doc("Offline Device", op.device), approved=True)


def _installer():
	"""Newest installer in the site's private folder, written there by the build script."""
	folder = frappe.get_site_path("private", "offline_desktop")
	try:
		with open(os.path.join(folder, "latest.json")) as f:
			info = json.load(f)
	except FileNotFoundError:
		return None
	path = os.path.join(folder, os.path.basename(info["file"]))
	return {**info, "path": path} if os.path.exists(path) else None


def _may_install():
	if not {ROLE, "System Manager"} & set(frappe.get_roles()):
		frappe.throw(_("Ask your administrator for the role {0}").format(ROLE), frappe.PermissionError)


@frappe.whitelist()
def workspace_info():
	if config.is_client():
		from offline_sync.client import status

		return {"on_pc": True, "status": status()}
	_may_install()
	found = _installer()
	return {
		"on_pc": False,
		"enabled": config.is_main(),
		"installer": found and {"version": found["version"], "size": os.path.getsize(found["path"]) // 2**20},
		"devices": frappe.get_all(
			"Offline Device", filters={"user": frappe.session.user}, fields=["name", "device_name", "last_sync", "enabled"], order_by="device_number"
		),
	}


@frappe.whitelist(methods=["GET"])
def download_desktop():
	"""Streams the installer. Its file name carries the site address, so the user types nothing."""
	from werkzeug.utils import send_file

	_may_install()
	found = _installer()
	if not found or not config.is_main():
		frappe.throw(_("The desktop program is not available yet"), frappe.DoesNotExistError)
	# The address this user's browser reached, which works from their PC. The configured name may not.
	scheme = frappe.get_request_header("X-Forwarded-Proto") or frappe.request.scheme
	address = frappe.request.host.replace(":", "!") + ("" if scheme == "https" else "!http")
	return send_file(
		found["path"], environ=frappe.request.environ, as_attachment=True, download_name=f"Offline-Setup_{address}_.exe"
	)
