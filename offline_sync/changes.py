"""Change tracking through database triggers.

Triggers see every write, including raw SQL that skips Document.save(). Each write leaves its
key in a raw table inside the same transaction. On the main site `publish()` moves committed keys
into a log ordered by commit, so a device can follow it with one cursor and never miss a row that
committed late.
"""

import hashlib

import frappe

from offline_sync import config

RAW = "__offline_raw"
LOG = "__offline_changes"
STATE = "__offline_state"


def create_tables():
	frappe.db.sql_ddl(
		f"""CREATE TABLE IF NOT EXISTS `{RAW}` (
			id BIGINT AUTO_INCREMENT PRIMARY KEY, dt VARCHAR(140) NOT NULL, dn VARCHAR(255) NOT NULL,
			op VARCHAR(40), KEY k_row (dt, dn), KEY k_op (op)
		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
	)
	frappe.db.sql_ddl(
		f"""CREATE TABLE IF NOT EXISTS `{LOG}` (
			seq BIGINT AUTO_INCREMENT PRIMARY KEY, dt VARCHAR(140) NOT NULL, dn VARCHAR(255) NOT NULL,
			UNIQUE KEY k_row (dt, dn)
		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
	)
	frappe.db.sql_ddl(
		f"""CREATE TABLE IF NOT EXISTS `{STATE}` (k VARCHAR(80) PRIMARY KEY, v LONGTEXT)
		ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
	)


def tracked_doctypes() -> list[str]:
	"""Every DocType that has its own table and is synced."""
	tables = set(frappe.db.get_tables(cached=False))
	# Plain SQL: this also runs on a PC whose database is still empty.
	rows = frappe.db.sql("SELECT name FROM `tabDocType` WHERE issingle = 0 AND is_virtual = 0", pluck=True)
	return sorted(d for d in rows if d not in config.EXCLUDED and f"tab{d}" in tables)


def _trigger_name(doctype, event):
	return f"offl_{event[0].lower()}_{hashlib.md5(doctype.encode()).hexdigest()[:20]}"


def trigger_statements(doctype) -> dict:
	"""The three CREATE TRIGGER statements of a table, by trigger name."""
	key = "doctype" if doctype == "Singles" else "name"
	literal = "'" + doctype.replace("\\", "\\\\").replace("'", "''") + "'"

	def add(alias):
		return f"INSERT INTO `{RAW}` (dt, dn, op) VALUES ({literal}, {alias}.`{key}`, @offline_op);"

	bodies = {
		"INSERT": add("NEW"),
		"DELETE": add("OLD"),
		"UPDATE": add("NEW") + f" IF NOT (NEW.`{key}` <=> OLD.`{key}`) THEN {add('OLD')} END IF;",
	}
	return {
		_trigger_name(doctype, event): f"CREATE TRIGGER `{_trigger_name(doctype, event)}` AFTER {event} "
		f"ON `tab{doctype}` FOR EACH ROW BEGIN IF @offline_apply IS NULL THEN {body} END IF; END"
		for event, body in bodies.items()
	}


def _create_triggers(doctype, existing=()):
	for name, statement in trigger_statements(doctype).items():
		if name not in existing:
			frappe.db.sql_ddl(statement)


def ensure_triggers(log_new=False):
	"""`log_new` also reports the rows a table already holds when it is tracked for the first time,
	such as records an app brought along while it was installed."""
	existing = set(
		frappe.db.sql(
			"SELECT trigger_name FROM information_schema.triggers WHERE trigger_schema = DATABASE()",
			pluck=True,
		)
	)
	for doctype in [*tracked_doctypes(), "Singles"]:
		new = _trigger_name(doctype, "INSERT") not in existing
		_create_triggers(doctype, existing)
		if new and log_new and doctype != "Singles":
			frappe.db.sql(f"INSERT INTO `{RAW}` (dt, dn) SELECT %s, name FROM `tab{doctype}`", doctype)


def drop_triggers():
	for name in frappe.db.sql(
		"SELECT trigger_name FROM information_schema.triggers "
		"WHERE trigger_schema = DATABASE() AND trigger_name LIKE 'offl\\_%%'",
		pluck=True,
	):
		frappe.db.sql_ddl(f"DROP TRIGGER IF EXISTS `{name}`")


def on_doctype_update(doc, method=None):
	"""A DocType created at runtime needs its triggers too."""
	if not config.role() or frappe.flags.in_install or frappe.flags.in_migrate:
		return
	if doc.issingle or doc.is_virtual or doc.name in config.EXCLUDED:
		return
	if not frappe.db.table_exists(doc.name, cached=False):
		return
	existing = set(
		frappe.db.sql(
			"SELECT trigger_name FROM information_schema.triggers "
			"WHERE trigger_schema = DATABASE() AND event_object_table = %s",
			f"tab{doc.name}",
			pluck=True,
		)
	)
	_create_triggers(doc.name, existing)


def publish(limit=20000) -> int:
	"""Move committed raw keys to the ordered log. Returns the newest sequence number."""
	frappe.db.commit()  # start from a fresh snapshot
	if not frappe.db.sql("SELECT GET_LOCK(CONCAT(DATABASE(), ':offline_publish'), 20)")[0][0]:
		frappe.throw("Change log is busy, try again")
	try:
		while True:
			rows = frappe.db.sql(f"SELECT id, dt, dn FROM `{RAW}` ORDER BY id LIMIT {int(limit)}")
			if not rows:
				break
			keys = list(dict.fromkeys((dt, dn) for _id, dt, dn in rows))
			for part in _chunks(keys, 1000):
				marks = ", ".join(["(%s, %s)"] * len(part))
				# REPLACE gives the row a new, higher sequence number.
				frappe.db.sql(
					f"REPLACE INTO `{LOG}` (dt, dn) VALUES {marks}", [v for key in part for v in key]
				)
			for part in _chunks([r[0] for r in rows], 1000):
				frappe.db.sql(f"DELETE FROM `{RAW}` WHERE id IN ({', '.join(['%s'] * len(part))})", part)
			frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		raise
	finally:
		frappe.db.sql("SELECT RELEASE_LOCK(CONCAT(DATABASE(), ':offline_publish'))")
	return frappe.db.sql(f"SELECT COALESCE(MAX(seq), 0) FROM `{LOG}`")[0][0]


def _chunks(items, size):
	for i in range(0, len(items), size):
		yield items[i : i + size]


def get_state(key, default=None):
	row = frappe.db.sql(f"SELECT v FROM `{STATE}` WHERE k = %s", key)
	return row[0][0] if row else default


def set_state(key, value):
	frappe.db.sql(f"REPLACE INTO `{STATE}` (k, v) VALUES (%s, %s)", (key, value))
