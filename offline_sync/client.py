"""Desktop side: first download, and the push/pull cycle."""

import base64
import json
import os
import time

import frappe
import requests
from frappe.utils import cint, now

from offline_sync import changes, config
from offline_sync.context import Context, activate
from offline_sync.diff import compare, is_empty

OPEN = ("Pending", "Conflict", "Failed", "Needs Approval")


class UpdateNeeded(Exception):
	pass


# Sent by a proxy in front of a site that is down, or by a site in maintenance.
GATEWAY_ERRORS = {502, 503, 504, *range(520, 531)}
CONNECTION = "offline_sync_connection"


class Remote:
	def __init__(self, url=None, code=None, token=None):
		conf = frappe.conf
		self.url = (url or conf.offline_main_url).rstrip("/")
		self.session = requests.Session()
		self.session.headers.update(
			{
				"X-Offline-Device": f"{code or conf.offline_device_code}:{token or conf.offline_device_token}",
				"X-Offline-Apps": json.dumps(config.app_versions()),
			}
		)
		if host := conf.offline_main_host:
			self.session.headers["Host"] = host

	def call(self, method, **data):
		"""Waits its turn when the main site is serving other PCs."""
		for _turn in range(400):
			answer = self._post(method, data)
			if not (isinstance(answer, dict) and "offline_wait" in answer):
				return answer
			time.sleep(answer["offline_wait"])
		raise requests.Timeout("The main site stayed busy")

	def reachable(self):
		"""Quick and light check that the main site itself answers."""
		try:
			return self.session.get(f"{self.url}/api/method/ping", timeout=(4, 6)).json().get("message") == "pong"
		except (requests.RequestException, ValueError, AttributeError):
			return False

	def _post(self, method, data):
		response = self.session.post(f"{self.url}/api/method/offline_sync.api.{method}", json=data, timeout=(10, 180))
		if response.status_code in GATEWAY_ERRORS:
			raise requests.ConnectionError(f"The main site is not answering ({response.status_code})")
		if response.status_code != 200:
			text = _server_message(response)
			if "Update needed" in text:
				raise UpdateNeeded(text)
			raise requests.HTTPError(f"{response.status_code}: {text}", response=response)
		return response.json().get("message")


def _server_message(response):
	try:
		body = response.json()
		messages = [json.loads(m).get("message", "") for m in json.loads(body.get("_server_messages") or "[]")]
		return " ".join(messages) or body.get("exception") or body.get("message") or response.reason
	except ValueError:
		return response.reason


# ---------------------------------------------------------------- first download


def sign_in(url, user, password, device_name, host=None) -> dict:
	"""Registers this PC with the user's normal login. The password is not kept."""
	session = requests.Session()
	if host:
		session.headers["Host"] = host
	url = url.rstrip("/")
	response = session.post(f"{url}/api/method/login", json={"usr": user, "pwd": password}, timeout=30)
	body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
	if response.status_code == 401:
		raise PermissionError("Wrong user name or password")
	if response.status_code != 200:
		raise ConnectionError(_server_message(response))
	if body.get("verification") or body.get("tmp_id"):
		raise PermissionError("This user signs in with a code. Ask your administrator to set up this PC.")
	session.cookies.set("sid", response.cookies.get("sid"))
	response = session.post(f"{url}/api/method/offline_sync.api.register", json={"device_name": device_name}, timeout=30)
	if response.status_code != 200:
		raise PermissionError(_server_message(response))
	return {**response.json()["message"], "url": url, "host": host}


def create_site(site, registration, db, progress=None):
	"""Builds the local site from the main site's structure and data.

	`db` holds the local server's address and administrator login: host, port, user, password."""
	import secrets

	root = os.path.abspath(site)
	if os.path.exists(os.path.join(root, "site_config.json")):
		raise FileExistsError(f"{site} already exists")
	name, password = "_" + secrets.token_hex(8), secrets.token_hex(16)
	for folder in ("public/files", "private/files", "private/backups", "logs", "locks"):
		os.makedirs(os.path.join(root, folder), exist_ok=True)
	conf = {
		"db_type": "mariadb",
		"db_host": db["host"],
		"db_port": db["port"],
		"db_name": name,
		"db_user": name,
		"db_password": password,
		"encryption_key": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
		"offline_apps": list(registration["apps"]),
		"offline_main_url": registration["url"],
		"offline_main_host": registration.get("host"),
		"offline_device_code": registration["device_code"],
		"offline_device_number": registration["device_number"],
		"offline_device_token": registration["token"],
	}
	part = os.path.join(root, "site_config.part.json")
	with open(part, "w") as f:
		json.dump(conf, f, indent=1)

	connection = _root_connection(db)
	cursor = connection.cursor()
	cursor.execute(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
	for host in ("localhost", "127.0.0.1"):
		cursor.execute(f"CREATE USER '{name}'@'{host}' IDENTIFIED BY '{password}'")
		cursor.execute(f"GRANT ALL PRIVILEGES ON `{name}`.* TO '{name}'@'{host}'")
	os.replace(part, os.path.join(root, "site_config.json"))
	try:
		frappe.init(site, sites_path=".", force=True)
		from offline_sync import patching

		patching.apply()
		remote = Remote()
		structure = remote.call("structure")
		triggers = [list(changes.trigger_statements(d).values()) for d in structure["tracked"]]
		_run_parallel(db, name, [[t] for t in structure["tables"]], progress)
		_run_parallel(db, name, triggers, progress)
		cursor.execute(f"USE `{name}`")
		for sequence in structure["sequences"]:
			cursor.execute(f"CREATE SEQUENCE `{sequence}` NOCACHE")
		connection.commit()
		frappe.connect()
		frappe.set_user("Administrator")
		r = registration
		provision(r["url"], r["token"], r["device_code"], r["device_number"], r.get("host"), progress=progress)
	except BaseException:
		# Nothing of value exists yet, so a broken first download leaves nothing behind.
		cursor.execute(f"DROP DATABASE IF EXISTS `{name}`")
		os.remove(os.path.join(root, "site_config.json"))
		raise
	finally:
		connection.close()


def _run_parallel(db, name, groups, progress=None, workers=6):
	"""Runs groups of statements on several connections; creating one table at a time is slow."""
	from concurrent.futures import ThreadPoolExecutor

	def work(part):
		connection = _root_connection(db)
		try:
			cursor = connection.cursor()
			cursor.execute(f"USE `{name}`")
			cursor.execute("SET foreign_key_checks = 0")
			for i, statements in enumerate(part):
				for statement in statements:
					cursor.execute(statement)
				if progress and part is parts[0] and i % 10 == 0:
					progress("structure", i, len(part))
			connection.commit()
		finally:
			connection.close()

	parts = [groups[i::workers] for i in range(workers)]
	with ThreadPoolExecutor(workers) as pool:
		list(pool.map(work, parts))


def _root_connection(db):
	try:
		import MySQLdb as driver
	except ImportError:
		import pymysql as driver
	return driver.connect(host=db["host"], port=int(db["port"]), user=db["user"], password=db["password"], charset="utf8mb4")


def provision(url, token, device_code, device_number, host=None, progress=None):
	"""Replace this local site's data with a copy of the main site."""
	from frappe.installer import update_site_config

	if config.role() == config.CLIENT and has_open_operations():
		frappe.throw("This PC still has work that is not synced")
	say = progress or (lambda *a: None)
	values = {
		"offline_main_url": url,
		"offline_main_host": host,
		"offline_device_code": device_code,
		"offline_device_number": device_number,
		"offline_device_token": token,
		"mute_emails": 1,
		"pause_scheduler": 1,
	}
	for key, value in values.items():
		update_site_config(key, value)
		frappe.local.conf[key] = value

	remote = Remote()
	manifest = remote.call("manifest")
	_check_apps(manifest)
	update_site_config("server_script_enabled", manifest["server_scripts"])
	changes.create_tables()

	with applying():
		local = changes.tracked_doctypes()
		for doctype in [*local, "Singles"]:
			if doctype == "Singles":
				frappe.db.sql(
					"DELETE FROM `tabSingles` WHERE doctype NOT IN %(skip)s", {"skip": sorted(config.EXCLUDED)}
				)
			elif frappe.db.sql(f"SELECT 1 FROM `tab{doctype}` LIMIT 1"):
				frappe.db.sql(f"DELETE FROM `tab{doctype}`")
		filled = manifest["filled"]
		first = [d for d in config.SCHEMA if d in filled]
		# Module and app records are needed before DocTypes can be read.
		for doctype in ["Module Def", *first]:
			_download(remote, doctype)
	# This step is not one transaction: DDL commits. A broken first download is simply started again.
	frappe.db.commit()
	frappe.clear_cache()
	_match_schema(manifest["doctypes"])

	with applying():
		rest = [d for d in filled if d not in first and d != "Module Def"]
		for i, doctype in enumerate([*rest, "Singles"], 1):
			say("data", i, len(rest) + 1)
			_download(remote, doctype)
		for row in remote.call("logins"):
			frappe.db.sql(
				"REPLACE INTO `__Auth` (doctype, name, fieldname, password, encrypted) VALUES (%s, %s, %s, %s, %s)",
				(row["doctype"], row["name"], row["fieldname"], row["password"], row["encrypted"]),
			)
		changes.set_state("cursor", manifest["seq"])
		changes.set_state("blocked", json.dumps(manifest["blocked"]))
		frappe.db.sql(f"DELETE FROM `{changes.RAW}`")
	frappe.db.commit()
	update_site_config("offline_sync_role", config.CLIENT)
	frappe.local.conf.offline_sync_role = config.CLIENT
	frappe.clear_cache()
	changes.ensure_triggers()
	frappe.db.commit()


def _check_apps(manifest):
	if manifest["protocol"] != config.PROTOCOL or manifest["apps"] != config.app_versions():
		raise UpdateNeeded(f"The main site runs {manifest['apps']}, this PC has {config.app_versions()}")


def _download(remote, doctype):
	after = None
	while True:
		page = remote.call("snapshot", doctype=doctype, after=after)
		_write(doctype, page["rows"])
		after = page["next"]
		if not after:
			return


def _match_schema(doctypes):
	for doctype, columns in doctypes.items():
		if not frappe.db.table_exists(doctype, cached=False) or set(columns) - _columns(doctype):
			frappe.db.updatedb(doctype)
	frappe.db.commit()
	frappe.clear_cache()


# ---------------------------------------------------------------- writing rows


class applying:
	"""Rows from the main site are written as they are: no triggers, no hooks, no outbox."""

	def __enter__(self):
		self.ctx = activate(Context("suppress"))
		self.ctx.__enter__()
		frappe.db.sql("SET @offline_apply = 1")

	def __exit__(self, *error):
		if error[0]:
			frappe.db.rollback()
		frappe.db.sql("SET @offline_apply = NULL")
		self.ctx.__exit__(*error)


def _columns(doctype):
	return {r[0] for r in frappe.db.sql(f"SHOW COLUMNS FROM `tab{doctype}`")}


def _write(doctype, rows):
	if not rows:
		return
	known = {"doctype", "field", "value"} if doctype == "Singles" else _columns(doctype)
	columns = [c for c in rows[0] if c in known]
	line = "(" + ", ".join(["%s"] * len(columns)) + ")"
	names = ", ".join(f"`{c}`" for c in columns)
	for part in changes._chunks(rows, 200):
		frappe.db.sql(
			f"REPLACE INTO `tab{doctype}` ({names}) VALUES {', '.join([line] * len(part))}",
			[row.get(c) for row in part for c in columns],
		)


def _delete(doctype, name):
	if doctype != "Singles":
		frappe.db.sql(f"DELETE FROM `tab{doctype}` WHERE name = %s", str(name))


# ---------------------------------------------------------------- sync cycle


def has_open_operations():
	return bool(frappe.db.count("Offline Sync Operation", {"status": ("in", OPEN)}))


def sync() -> dict:
	"""Send local work, then bring this PC level with the main site. Safe to stop at any point."""
	if not config.is_client():
		frappe.throw("This site is not a desktop installation")
	frappe.db.commit()
	lock = "CONCAT(DATABASE(), ':offline_sync')"
	if not frappe.db.sql(f"SELECT GET_LOCK({lock}, 0)")[0][0]:
		return {"status": "busy"}
	result = {"pushed": 0, "rejected": 0, "received": 0}
	try:
		try:
			_cycle(result)
		except UpdateNeeded:
			frappe.db.rollback()
			if not _follow_apps():
				raise
			_cycle(result)
		result["status"] = "ok"
		changes.set_state("last_sync", now())
	except UpdateNeeded as e:
		frappe.db.rollback()
		result.update(status="update_needed", error=str(e))
	except requests.HTTPError as e:
		frappe.db.rollback()
		result.update(status="refused" if e.response.status_code in (401, 403) else "error", error=str(e))
	except requests.RequestException:
		# No network, a cut in the middle, or something else answering (a Wi-Fi login page).
		frappe.db.rollback()
		result["status"] = "offline"
	finally:
		frappe.db.sql(f"SELECT RELEASE_LOCK({lock})")
	changes.set_state("last_result", json.dumps(result))
	frappe.db.commit()
	return result


def _cycle(result):
	remote = Remote()
	for left in reversed(range(5)):
		try:
			_fold_corrections()
			_push(remote, result)
			_pull(remote, result)
			_settle(remote, result)
			_files(remote)
			return
		except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
			# The user saved something at the same moment. Every step may be repeated.
			frappe.db.rollback()
			if not left:
				raise
			time.sleep(0.5)


def _follow_apps():
	"""Apps were added to or removed from the main site after this PC was set up.

	False when the program on this PC does not hold the same code, so it has to be updated first.
	The records of the apps come with the normal change log. Every step may be repeated."""
	from frappe.installer import update_site_config

	remote = Remote()
	wanted = remote.call("apps")
	if dict(wanted) == config.app_versions():
		return False
	for app, version in wanted:
		try:
			if str(getattr(frappe.get_module(app), "__version__", "")) != version:
				return False
		except ImportError:
			return False
	apps = [app for app, _version in wanted]
	if set(apps) - set(config.app_versions()):
		_create_missing_tables(remote.call("structure"))
		page = remote.call("snapshot", doctype="Module Def", after=None)
		while True:
			_apply([["Module Def", row["name"], row] for row in page["rows"]])
			if not page["next"]:
				break
			page = remote.call("snapshot", doctype="Module Def", after=page["next"])
	with applying():
		frappe.db.sql(
			"UPDATE `tabDefaultValue` SET defvalue = %s WHERE parent = '__global' AND defkey = 'installed_apps'", json.dumps(apps)
		)
	frappe.db.commit()
	update_site_config("offline_apps", apps, validate=False)
	frappe.local.conf.offline_apps = apps
	frappe.clear_cache()
	return True


def _create_missing_tables(structure):
	have = {
		name.lower()
		for name in frappe.db.sql("SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE()", pluck=True)
	}
	# Only DocTypes: tables of Frappe itself, such as the number counters, have no DocType record.
	new = {f"tab{d}" for d in structure["tracked"] if d != "Singles" and not frappe.db.exists("DocType", d)}
	for statement in structure["tables"]:
		table = statement.split("`", 2)[1]
		if table.lower() in have:
			if table not in new or frappe.db.exists("Offline Sync Operation", {"ref_doctype": table[3:], "status": ("in", OPEN)}):
				continue
			frappe.db.sql_ddl(f"DROP TABLE `{table}`")  # left over from an app that was removed before
		frappe.db.sql_ddl(statement)
	for sequence in structure["sequences"]:
		if sequence.lower() not in have:
			frappe.db.sql_ddl(f"CREATE SEQUENCE `{sequence}` NOCACHE")


def _fold_corrections():
	"""When a rejected record was corrected on the PC, send it again with the corrections."""
	for op in frappe.get_all(
		"Offline Sync Operation",
		filters={"status": ("in", ("Failed", "Conflict")), "action": ("in", ("insert", "save"))},
		fields=["name", "ref_doctype", "ref_name", "payload"],
		order_by="name",
		limit=0,
	):
		payload, folded = json.loads(op.payload), []
		for later in frappe.get_all(
			"Offline Sync Operation",
			filters={"name": (">", op.name), "ref_doctype": op.ref_doctype, "ref_name": op.ref_name, "status": "Pending"},
			fields=["name", "action", "payload"],
			order_by="name",
			limit=0,
		):
			if later.action != "save":
				break
			data = json.loads(later.payload)
			payload.setdefault("more", []).append(data["diff"])
			payload["modified"] = data["modified"]
			folded.append(later.name)
		if folded:
			_set_op(op.name, status="Pending", payload=json.dumps(payload))
			for name in folded:
				_set_op(name, status="Discarded", error="Sent together with the first version")
	frappe.db.commit()


def _set_op(name, **values):
	sets = ", ".join(f"`{k}` = %s" for k in values)
	frappe.db.sql(f"UPDATE `tabOffline Sync Operation` SET {sets}, modified = %s WHERE name = %s", [*values.values(), now(), name])


def _push(remote, result):
	last = 0
	held = {
		(o.ref_doctype, o.ref_name)
		for o in frappe.get_all(
			"Offline Sync Operation", filters={"status": ("in", ("Failed", "Conflict"))}, fields=["ref_doctype", "ref_name"], limit=0
		)
	}
	while True:
		ops = frappe.db.sql(
			"""SELECT name, op_id, action, ref_doctype, ref_name, user, op_time, elevated, `force`, payload
			FROM `tabOffline Sync Operation`
			WHERE status IN ('Pending', 'Needs Approval') AND name > %s ORDER BY name LIMIT 1""",
			last,
			as_dict=True,
		)
		if not ops:
			return
		op = ops[0]
		last = op.pop("name")
		key = (op.ref_doctype, op.ref_name)
		if key in held:  # an earlier action on this record is waiting for a decision
			continue
		op.payload, op.op_time = json.loads(op.payload), str(op.op_time)
		answer = remote.call("push", ops=[op])[0]
		_set_op(
			last,
			status=answer["status"],
			error=answer.get("error") or "",
			details=json.dumps(answer["details"]) if answer.get("details") else None,
		)
		frappe.db.commit()
		if answer["status"] == "Pending":
			return  # still in the queue, sent first next time
		if answer["status"] == "Synced":
			result["pushed"] += 1
		else:
			result["rejected"] += 1
			held.add(key)


def _pull(remote, result):
	while True:
		page = remote.call("pull", cursor=cint(changes.get_state("cursor", 0)))
		_apply(page["items"])
		changes.set_state("cursor", page["cursor"])
		frappe.db.commit()
		result["received"] += len(page["items"])
		if not page["more"]:
			_follow_access(remote, set(page["blocked"]))
			return


def _follow_access(remote, blocked):
	"""The user's permissions changed on the main site: fetch what is allowed now, remove what no longer is."""
	known = changes.get_state("blocked")
	before = blocked if known is None else set(json.loads(known))
	opened, closed = before - blocked, blocked - before
	for doctype in sorted(opened):
		if not frappe.db.exists("DocType", doctype):
			continue
		meta = frappe.get_meta(doctype)
		if meta.issingle:
			_apply(remote.call("fetch", keys=[["Singles", doctype]]))
			continue
		for table in [doctype, *{df.options for df in meta.get_table_fields()}]:
			after = None
			while frappe.db.table_exists(table):
				page = remote.call("snapshot", doctype=table, after=after)
				_apply([[table, row["name"], row] for row in page["rows"]])
				after = page["next"]
				if not after:
					break
	for doctype in sorted(closed):
		if not frappe.db.exists("DocType", doctype):
			continue
		if frappe.db.exists("Offline Sync Operation", {"ref_doctype": doctype, "status": ("in", OPEN)}):
			blocked = blocked - {doctype}  # unsent work first; tried again at the next sync
			continue
		meta = frappe.get_meta(doctype)
		with applying():
			if meta.issingle:
				frappe.db.sql("DELETE FROM `tabSingles` WHERE doctype = %s", doctype)
			else:
				for table in {df.options for df in meta.get_table_fields()}:
					if frappe.db.table_exists(table):
						frappe.db.sql(f"DELETE FROM `tab{table}` WHERE parenttype = %s", doctype)
				frappe.db.sql(f"DELETE FROM `tab{doctype}`")
	changes.set_state("blocked", json.dumps(sorted(blocked)))
	frappe.db.commit()
	if opened or closed:
		frappe.clear_cache()


def _protected(keys):
	"""Rows that hold local work the main site has not accepted yet."""
	if not keys:
		return set()
	rows = frappe.db.sql(
		f"""SELECT DISTINCT r.dt, r.dn FROM `{changes.RAW}` r
		LEFT JOIN `tabOffline Sync Operation` o ON o.op_id = r.op
		WHERE (r.dt, r.dn) IN %(keys)s AND (r.op IS NULL OR o.status IN %(open)s)""",
		{"keys": keys, "open": OPEN},
	)
	return {(dt, dn.lower()) for dt, dn in rows}


def _apply(items):
	# A DocType can only be read when its module is known.
	_apply_rows([i for i in items if i[0] == "Module Def"])
	structure = [i for i in items if i[0] in config.SCHEMA]
	if structure:
		_apply_rows(structure)
		affected = {i[1] for i in structure if i[0] == "DocType" and i[2]}
		affected |= {r.get("dt") or r.get("doc_type") or r.get("parent") for _d, _n, r in structure if r}
		frappe.db.commit()
		frappe.clear_cache()
		for doctype in sorted(d for d in affected if d and frappe.db.exists("DocType", d)):
			meta = frappe.get_meta(doctype)
			if not meta.issingle and not meta.is_virtual:
				frappe.db.updatedb(doctype)
		_drop_removed([i[1] for i in structure if i[0] == "DocType" and i[2] is None])
		changes.ensure_triggers()
		frappe.db.commit()
	_apply_rows([i for i in items if i[0] not in (*config.SCHEMA, "Module Def")])


def _drop_removed(doctypes):
	"""A DocType that is gone from the main site takes its table along, unless unsent work needs it."""
	for doctype in doctypes:
		if (
			frappe.db.exists("DocType", doctype)
			or not frappe.db.table_exists(doctype, cached=False)
			or frappe.db.exists("Offline Sync Operation", {"ref_doctype": doctype, "status": ("in", OPEN)})
		):
			continue
		frappe.db.sql_ddl(f"DROP TABLE `tab{doctype}`")


def _apply_rows(items):
	if not items:
		return
	skip = _protected([(dt, str(dn)) for dt, dn, _row in items])
	groups = {}
	with applying():
		for dt, dn, row in items:
			if (dt, str(dn).lower()) in skip or not frappe.db.table_exists(dt):
				continue
			if dt == "Singles":
				frappe.db.sql("DELETE FROM `tabSingles` WHERE doctype = %s", dn)
				_write("Singles", row)
			elif row is None:
				_delete(dt, dn)
			else:
				groups.setdefault(dt, []).append(row)
		for dt, rows in groups.items():
			_write(dt, rows)
		frappe.db.commit()
	for dt, dn, row in items:
		if dt == "Singles":
			frappe.clear_document_cache(dn, dn)
			frappe.db.value_cache.pop(dn, None)
		else:
			frappe.clear_document_cache(dt, dn)
			if row and row.get("parenttype"):
				frappe.clear_document_cache(row["parenttype"], row["parent"])
	if {"DefaultValue", "Singles", "Has Role", "User Permission", "Translation", "Workspace"} & {i[0] for i in items}:
		frappe.clear_cache()


def _settle(remote, result):
	"""Rows touched by finished actions take the main site's final version.

	The PC calculated its own stock and ledger rows while offline. Here they are replaced by the
	rows the main site calculated, so both sides end up identical."""
	while True:
		rows = frappe.db.sql(
			f"""SELECT r.dt, r.dn, MAX(r.id), SUM(r.op IS NULL) FROM `{changes.RAW}` r
			LEFT JOIN `tabOffline Sync Operation` o ON o.op_id = r.op
			GROUP BY r.dt, r.dn HAVING SUM(COALESCE(o.status, '') IN %(open)s) = 0
			ORDER BY MAX(r.id) LIMIT 500""",
			{"open": OPEN},
		)
		if not rows:
			return
		items = remote.call("fetch", keys=[[r[0], r[1]] for r in rows])
		found = {(dt, str(dn).lower()): row for dt, dn, row in items}
		for dt, dn, last, untracked in rows:
			if untracked and (dt, dn.lower()) in found:
				_keep_copy(dt, dn, found[(dt, dn.lower())])
			frappe.db.sql(f"DELETE FROM `{changes.RAW}` WHERE dt = %s AND dn = %s AND id <= %s", (dt, dn, last))
		_apply(items)
		frappe.db.commit()


def _keep_copy(dt, dn, remote_row):
	"""Code wrote straight to the database outside any action. Keep the local values for review."""
	if dt == "Singles" or frappe.get_meta(dt).istable:
		return
	local = frappe.db.sql(f"SELECT * FROM `tab{dt}` WHERE name = %s", dn, as_dict=True)
	if not local:
		return
	diff = compare(remote_row or {}, {k: v if v is None or isinstance(v, int | float) else str(v) for k, v in local[0].items()}, frappe.get_meta(dt))
	diff["fields"] = {f: v for f, v in diff["fields"].items() if f not in config.NOISE}
	if is_empty(diff):
		return
	from offline_sync.capture import record

	op_id = frappe.generate_hash(length=32)
	record(op_id, "direct write", dt, dn, {"at": now(), "diff": diff})
	frappe.db.sql(
		"UPDATE `tabOffline Sync Operation` SET status = 'Local Copy', error = %s WHERE op_id = %s",
		("Written directly to the database on this PC, so it was not sent", op_id),
	)


def _files(remote, limit=200):
	"""Fetch attachments that are listed but not on this PC yet."""
	done = set(json.loads(changes.get_state("missing_files", "[]")))
	for name, url, private in frappe.db.sql(
		"SELECT name, file_url, is_private FROM `tabFile` WHERE is_folder = 0 AND file_url REGEXP '^/(private/)?files/'"
	):
		base = os.path.realpath(frappe.get_site_path("private" if private else "public", "files"))
		path = os.path.realpath(os.path.join(base, url.split("/files/", 1)[1]))
		if name in done or not path.startswith(base + os.sep) or os.path.exists(path):
			continue
		if limit <= 0:
			break
		limit -= 1
		try:
			content = remote.call("download", name=name)
		except requests.HTTPError:
			content = None
		if content is None:
			done.add(name)
			continue
		os.makedirs(os.path.dirname(path), exist_ok=True)
		with open(path + ".part", "wb") as f:
			f.write(base64.b64decode(content))
		os.replace(path + ".part", path)
	changes.set_state("missing_files", json.dumps(sorted(done)))


# ---------------------------------------------------------------- review screen


def _own_op(name):
	op = frappe.get_doc("Offline Sync Operation", name)
	if not config.is_client() or op.status not in OPEN:
		frappe.throw(frappe._("This action is already finished"))
	if op.user != frappe.session.user:
		frappe.only_for("System Manager")
	return op


@frappe.whitelist(methods=["POST"])
def retry(name: str | int, keep_mine: bool = False):
	op = _own_op(name)
	_set_op(op.name, status="Pending", force=int(bool(keep_mine)), error="")


@frappe.whitelist(methods=["POST"])
def discard(name: str | int):
	"""Drop this action, and later ones on the same record, in favour of the main site's version."""
	op = _own_op(name)
	for later in frappe.get_all(
		"Offline Sync Operation",
		filters={"name": (">=", op.name), "ref_doctype": op.ref_doctype, "ref_name": op.ref_name, "status": ("in", OPEN)},
		pluck="name",
	):
		_set_op(later, status="Discarded")


@frappe.whitelist(methods=["POST"])
def sync_now():
	return sync()


def note_connection(online):
	"""Remembers whether the main site answers, for the notice on every page. True when that changed."""
	before = frappe.cache().get_value(CONNECTION, expires=True)
	changed = not before or before["online"] != online
	since = now() if changed else before["since"]
	frappe.cache().set_value(CONNECTION, {"online": online, "since": since}, expires_in_sec=60)
	return bool(before) and changed


def is_online(last_result):
	seen = frappe.cache().get_value(CONNECTION, expires=True)
	return seen["online"] if seen else last_result.get("status") != "offline"


@frappe.whitelist()
def status():
	if not config.is_client():
		return None
	last_result = json.loads(changes.get_state("last_result", "{}"))
	return {
		"online": is_online(last_result),
		"main_site": frappe.conf.offline_main_url,
		"waiting": frappe.db.count("Offline Sync Operation", {"status": "Pending"}),
		"review": frappe.db.count("Offline Sync Operation", {"status": ("in", ("Conflict", "Failed"))}),
		"approval": frappe.db.count("Offline Sync Operation", {"status": "Needs Approval"}),
		"last_sync": changes.get_state("last_sync"),
		"last_result": last_result,
	}
