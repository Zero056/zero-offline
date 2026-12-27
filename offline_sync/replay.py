"""Main site: carry out an action from a device, exactly once, with the user's own permissions."""

import base64
import json
import os
import time

import frappe
from frappe.utils import get_datetime, now_datetime, strip_html

from offline_sync import config
from offline_sync.context import Context, activate, frozen_time
from offline_sync.diff import SyncConflict, compare, merge, norm, serialize

FINAL = ("Synced", "Discarded")


BUSY = (frappe.QueryDeadlockError, frappe.QueryTimeoutError)


def process(op: dict, device, approved=False) -> dict:
	"""A busy database is no reason to reject work: try again, then leave it in the PC's queue."""
	for attempt in range(3):
		try:
			return _process(op, device, approved)
		except BUSY:
			frappe.db.rollback()
			time.sleep(0.2 * (attempt + 1))
	return {"op_id": op["op_id"], "status": "Pending", "error": "The main site is busy"}


def _process(op, device, approved):
	"""Every operation is its own transaction. The unique op_id makes a repeat harmless."""
	frappe.db.commit()
	stored = frappe.db.get_value(
		"Offline Sync Operation", {"op_id": op["op_id"]}, ["name", "status", "error", "force"], as_dict=True
	)
	if stored and (stored.status in FINAL or (stored.status == "Needs Approval" and not approved)):
		return {"op_id": op["op_id"], "status": stored.status, "error": stored.error}

	session_user = frappe.session.user
	frappe.local.message_log = []
	result = {"op_id": op["op_id"], "status": "Synced", "error": "", "details": []}
	try:
		if op["user"] not in device.allowed_users():
			raise frappe.PermissionError("This device may not act for this user")
		if not config.syncable(op["ref_doctype"]):
			raise frappe.PermissionError("This record type is not synced")
		_store(op, device, result, stored)
		frappe.set_user(op["user"])
		_apply(op, elevated=approved or bool(device.trust_elevated))
		frappe.set_user(session_user)
		frappe.db.commit()
	except BUSY:
		frappe.db.rollback()
		frappe.set_user(session_user)
		raise
	except Exception as e:
		frappe.db.rollback()
		frappe.set_user(session_user)
		result.update(_describe(e, op))
		stored = frappe.db.get_value("Offline Sync Operation", {"op_id": op["op_id"]}, ["name"], as_dict=True)
		_store(op, device, result, stored)
		frappe.db.commit()
	finally:
		frappe.local.message_log = []
	return result


def _describe(e, op):
	messages = [strip_html(str(m.get("message", ""))) for m in frappe.local.message_log if isinstance(m, dict)]
	text = "\n".join(m for m in messages if m) or strip_html(str(e)) or type(e).__name__
	if isinstance(e, SyncConflict):
		return {"status": "Conflict", "error": str(e), "details": e.details}
	if isinstance(e, frappe.PermissionError) and op.get("elevated"):
		return {"status": "Needs Approval", "error": text}
	if not isinstance(e, frappe.ValidationError | frappe.PermissionError):
		frappe.log_error(f"Offline sync: {op['action']} {op['ref_doctype']} {op['ref_name']}")
	return {"status": "Failed", "error": text[:2000]}


def _store(op, device, result, stored):
	stamp = str(now_datetime())
	values = {
		"status": result["status"],
		"error": result["error"],
		"details": json.dumps(result["details"], default=str) if result.get("details") else None,
		"force": int(op.get("force") or 0),
		"modified": stamp,
	}
	if stored:
		frappe.db.set_value("Offline Sync Operation", stored.name, values, update_modified=False)
		return
	payload = op["payload"]
	if values["status"] == "Synced" and "content" in payload:
		payload = {k: v for k, v in payload.items() if k != "content"}
	frappe.get_doc(
		{
			"doctype": "Offline Sync Operation",
			**values,
			**{k: op.get(k) for k in ("op_id", "action", "ref_doctype", "ref_name", "user", "op_time", "elevated")},
			"device": device.name,
			"creation": stamp,
			"owner": op["user"],
			"modified_by": op["user"],
			"payload": json.dumps(payload, default=str),
		}
	).db_insert()


def _apply(op, elevated):
	payload = op["payload"]
	# Dates, postings and history show when the work was done, not when it synced.
	moment = min(get_datetime(payload.get("at") or op["op_time"]), now_datetime())
	ctx = Context("replay", op["op_id"], payload.get("names"))
	with activate(ctx), frozen_time(moment):
		ACTIONS[op["action"]](op, payload, ctx, elevated)


def _flags(doc, payload, elevated):
	if elevated:
		doc.flags.update(payload.get("flags") or {})
		doc.flags.ignore_permissions = True


def _keep_posting_time(doc):
	if doc.meta.has_field("set_posting_time"):
		doc.set_posting_time = 1


def _insert(op, payload, ctx, elevated):
	data = payload["doc"]
	if data["name"] and not frappe.get_meta(data["doctype"]).issingle:
		if frappe.db.exists(data["doctype"], data["name"]):
			return _insert_existing(op, payload, ctx, elevated)
	left_out = {"creation", "modified", "owner", "modified_by"}
	if isinstance(data["name"], int):
		left_out.add("name")  # numbered by the database: apps never see such a name before it is saved
	doc = frappe.get_doc({k: v for k, v in data.items() if k not in left_out})
	for later in payload.get("more") or []:  # corrections made on the PC after a rejection
		merge(doc, later, force=True)
	ctx.root = doc
	_flags(doc, payload, elevated)
	_keep_posting_time(doc)
	if payload.get("content") is not None:
		_write_file(doc, base64.b64decode(payload["content"]))
		ctx.state = doc.file_url
	doc.insert(set_name=data["name"], set_child_names=False)
	_align_modified(doc, payload)


def _insert_existing(op, payload, ctx, elevated):
	"""Both sides created a record with the same name, for example the same customer."""
	data = payload["doc"]
	doc = frappe.get_doc(data["doctype"], data["name"], for_update=True)
	if not elevated:
		doc.check_permission("read")
	theirs = serialize(doc)
	diff = compare(theirs, data, doc.meta)
	# Only what the user filled in counts; row names differ on each side by nature.
	fields = {f: v for f, v in diff["fields"].items() if norm(v[1]) != ""}
	if not fields:
		return
	if not op.get("force") or doc.docstatus != 0:
		raise SyncConflict(
			f"{data['doctype']} {data['name']} was also created on the main site",
			[{"field": doc.meta.get_label(f) or f, "yours": str(v[1]), "main": str(v[0] or "")} for f, v in fields.items()],
		)
	ctx.root = doc
	_flags(doc, payload, elevated)
	merge(doc, {"fields": fields, "tables": {}}, force=True)
	doc.save()


def _write_file(doc, content):
	base = os.path.realpath(frappe.get_site_path("private" if doc.is_private else "public", "files"))
	path = os.path.realpath(os.path.join(base, os.path.basename(doc.file_url or "")))
	if os.path.dirname(path) != base:
		raise frappe.PermissionError("Invalid file path")
	if len(content) > 25 * 1024 * 1024:
		raise frappe.ValidationError("File is too large")
	if os.path.exists(path):
		with open(path, "rb") as f:
			if f.read() != content:
				raise SyncConflict("A different file with this name exists", [])
		return
	doc.check_permission("create")
	doc.validate_file_extension()
	with open(path, "wb") as f:
		f.write(content)
	frappe.db.after_rollback.add(lambda: os.path.exists(path) and os.remove(path))


def _change(op, payload, ctx, elevated):
	try:
		doc = frappe.get_doc(op["ref_doctype"], op["ref_name"], for_update=True)
	except frappe.DoesNotExistError:
		raise SyncConflict(
			f"{op['ref_doctype']} {op['ref_name']} no longer exists on the main site", []
		) from None
	if not elevated:
		doc.check_permission("read")
	same_base = str(doc.modified) == payload.get("base_modified")
	base = payload.get("base_docstatus", 0)
	if int(doc.docstatus or 0) != base:
		words = {0: "draft", 1: "submitted", 2: "cancelled"}
		raise SyncConflict(
			f"It is already {words[int(doc.docstatus)]} on the main site",
			[{"field": "Status", "yours": op["action"], "main": words[int(doc.docstatus)]}],
		)
	ctx.root = doc
	_flags(doc, payload, elevated)
	merge(doc, payload["diff"], force=op.get("force"))
	for later in payload.get("more") or []:  # corrections made on the PC after a rejection
		merge(doc, later, force=op.get("force"))
	if op["action"] == "submit":
		_keep_posting_time(doc)
		doc.submit()
	elif op["action"] == "cancel":
		doc.cancel()
	else:
		doc.save()
	if same_base:
		_align_modified(doc, payload)


def _align_modified(doc, payload):
	"""Equal timestamps on both sides, so a form left open on the PC can still be saved."""
	if payload.get("modified") and not doc.meta.issingle:
		frappe.db.set_value(doc.doctype, doc.name, "modified", payload["modified"], update_modified=False)


def _delete(op, payload, ctx, elevated):
	if frappe.db.exists(op["ref_doctype"], op["ref_name"]):
		frappe.delete_doc(op["ref_doctype"], op["ref_name"], ignore_permissions=elevated)


def _rename(op, payload, ctx, elevated):
	from frappe.model.rename_doc import rename_doc

	rename_doc(
		op["ref_doctype"], op["ref_name"], payload["new"], merge=payload.get("merge"), ignore_permissions=elevated
	)


def _discard(op, payload, ctx, elevated):
	doc = frappe.get_doc(op["ref_doctype"], op["ref_name"])
	_flags(doc, payload, elevated)
	doc.discard()


def _set_value(op, payload, ctx, elevated):
	"""A direct write skips validation, so without approval it needs a plain editable draft."""
	conflicts = []
	for name, changes in payload["changes"].items():
		doc = frappe.get_doc(op["ref_doctype"], name)
		if not elevated:
			doc.check_permission("write")
			if doc.docstatus != 0:
				raise frappe.PermissionError(f"Direct change to submitted {doc.doctype} {name}")
		values = {}
		for field, (base, new) in changes.items():
			if not elevated and (df := doc.meta.get_field(field)) and df.permlevel:
				raise frappe.PermissionError(f"Direct change to protected field {field}")
			if op.get("force") or norm(doc.get(field)) in (norm(base), norm(new)):
				values[field] = new
			else:
				conflicts.append({"field": field, "yours": str(new), "main": str(doc.get(field)), "before": str(base)})
		if values and not conflicts:
			doc.db_set(values)
	if conflicts:
		raise SyncConflict("Someone changed the same fields on the main site", conflicts)


ACTIONS = {
	"insert": _insert,
	"save": _change,
	"submit": _change,
	"cancel": _change,
	"update_after_submit": _change,
	"delete": _delete,
	"rename": _rename,
	"discard": _discard,
	"set_value": _set_value,
}
