"""Desktop side: write every user action to the outbox, in the same transaction as the action."""

import base64
import json
import os
import uuid

import frappe
from frappe.utils import now

from offline_sync import config
from offline_sync.context import Context, activate, current
from offline_sync.diff import compare, is_empty, norm, serialize

RISKY_FLAGS = ("ignore_permissions", "ignore_mandatory", "ignore_validate", "ignore_links",
	"ignore_validate_update_after_submit")
MAX_FILE = 25 * 1024 * 1024


def capturing(doctype) -> bool:
	flags = frappe.flags
	return (
		config.is_client()
		and current() is None
		and not (flags.in_install or flags.in_migrate or flags.in_patch or flags.in_uninstall)
		and config.syncable(doctype)
	)


def record(op_id, action, doctype, name, payload, names=(), elevated=False):
	payload["names"] = list(names)
	stamp = now()
	frappe.get_doc(
		{
			"doctype": "Offline Sync Operation",
			"status": "Pending",
			"op_id": op_id,
			"action": action,
			"ref_doctype": doctype,
			"ref_name": str(name),
			"user": frappe.session.user,
			"owner": frappe.session.user,
			"modified_by": frappe.session.user,
			"creation": stamp,
			"modified": stamp,
			"op_time": payload.get("at") or stamp,
			"device": config.device_code(),
			"elevated": int(bool(elevated)),
			"payload": json.dumps(payload, default=str),
		}
	).db_insert()


def _final_modified(doc):
	if doc.meta.issingle:
		return None
	return str(frappe.db.get_value(doc.doctype, doc.name, "modified") or "")


def save(original, doc, args, kwargs, inserting):
	"""Wraps Document.insert and Document._save."""
	new = inserting or doc.get("__islocal") or not doc.get("name")
	before = None
	if not new:
		try:
			before = serialize(frappe.get_doc(doc.doctype, doc.name))
		except frappe.DoesNotExistError:
			frappe.clear_last_message()
	op_id = str(uuid.uuid4())
	ctx = Context("capture", op_id)
	ctx.root = doc
	given = serialize(doc)
	with activate(ctx, op_id):
		result = original(doc, *args, **kwargs)
		after = _written_state(ctx, doc, given)
		flags = {f: 1 for f in RISKY_FLAGS if doc.flags.get(f)}
		payload = {"at": str(doc.modified), "flags": flags, "modified": _final_modified(doc)}
		if new:
			action = "insert"
			payload["doc"] = after
			if doc.doctype == "File":
				_attach_content(doc, payload)
		else:
			action = getattr(doc, "_action", None) or "save"
			payload["diff"] = compare(before or {}, after, doc.meta)
			payload["base_modified"] = str((before or {}).get("modified") or "")
			payload["base_docstatus"] = (before or {}).get("docstatus", 0)
			if action == "save" and is_empty(payload["diff"]):
				return result
		record(op_id, action, doc.doctype, doc.name, payload, _written_names(ctx, doc), elevated=bool(flags))
	return result


def _written_names(ctx, doc):
	"""Validation may throw rows away and build them again, such as the advances of an invoice.
	The main site must not give the name of a row that was thrown away to the row that replaced it."""
	kept = {(row.doctype, row.name) for df in doc.meta.get_table_fields() for row in doc.get(df.fieldname) or []}
	return [n for n in ctx.names if tuple(n) not in ctx.rows or tuple(n) in kept]


def before_write(doc):
	"""Called just before the outermost document is written.

	This is what the user's action amounts to. Whatever on_update or on_submit adds later, such as
	the accounts of a new company, is produced again by the main site."""
	ctx = current()
	if ctx and ctx.mode == "capture" and doc is ctx.root and ctx.state is None:
		ctx.state = serialize(doc)


def _written_state(ctx, doc, given):
	final = serialize(doc)
	state = ctx.state
	if state is None:
		return final
	state["name"] = final["name"]
	_drop_own_links(doc.meta, state, given, ctx.names)
	for df in doc.meta.get_table_fields():
		# Rows added during validation receive their names only when they are written.
		names = {row.get("idx"): row["name"] for row in final.get(df.fieldname) or []}
		for row in state.get(df.fieldname) or []:
			row["name"] = row.get("name") or names.get(row.get("idx"))
		before = {row.get("idx"): row for row in given.get(df.fieldname) or []}
		for row in state.get(df.fieldname) or []:
			_drop_own_links(frappe.get_meta(df.options), row, before.get(row.get("idx")) or {}, ctx.names)
	return state


def _drop_own_links(meta, state, given, created):
	"""A link to a record that this same action created cannot exist on the main site yet.
	Put back what the user entered; the main site creates the record, with the same name, and links it."""
	made = {(dt, str(name)) for dt, name in created}
	for df in meta.get("fields", {"fieldtype": ("in", ("Link", "Dynamic Link"))}):
		target = df.options if df.fieldtype == "Link" else state.get(df.options)
		if state.get(df.fieldname) and (target, str(state[df.fieldname])) in made:
			if given.get(df.fieldname) is None:
				state.pop(df.fieldname)
			else:
				state[df.fieldname] = given[df.fieldname]


def _attach_content(doc, payload):
	if doc.is_folder or not (doc.file_url or "").startswith(("/files/", "/private/files/")):
		return
	path = doc.get_full_path()
	if os.path.exists(path):
		if os.path.getsize(path) > MAX_FILE:
			frappe.throw(frappe._("Files over 25 MB can only be added on the main site"))
		with open(path, "rb") as f:
			payload["content"] = base64.b64encode(f.read()).decode()


def simple(original, action, doctype, name, payload, elevated=False):
	"""Wraps delete, rename and discard."""
	op_id = str(uuid.uuid4())
	ctx = Context("capture", op_id)
	payload["at"] = now()
	with activate(ctx, op_id):
		result = original()
		if action == "rename":
			payload["new"] = result or payload["new"]
		record(op_id, action, doctype, name, payload, ctx.names, elevated)
	return result


def set_value(original, doctype, names, values):
	"""Wraps direct database updates made outside a document save."""
	fields = [f for f in values if f not in config.TECHNICAL_FIELDS and f not in config.NOISE]
	if not fields or len(names) > 500:
		return original()  # stays visible to the triggers
	before = {}
	for name in names:
		if doctype == name:
			before[name] = {f: frappe.db.get_single_value(doctype, f, cache=False) for f in fields}
		else:
			before[name] = frappe.db.get_value(doctype, name, fields, as_dict=True)
	op_id = str(uuid.uuid4())
	ctx = Context("capture", op_id)
	with activate(ctx, op_id):
		result = original()
		changes = {
			str(n): {f: [old.get(f), values[f]] for f in fields if norm(old.get(f)) != norm(values[f])}
			for n, old in before.items()
			if old
		}
		changes = {n: c for n, c in changes.items() if c}
		if changes:
			record(op_id, "set_value", doctype, next(iter(changes)), {"at": now(), "changes": changes}, (), True)
	return result
