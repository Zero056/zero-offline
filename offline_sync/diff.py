"""Turn documents into plain data, compare them, and merge field by field."""

from decimal import Decimal

import frappe
from frappe.utils import cstr

from offline_sync.config import TECHNICAL_FIELDS


class SyncConflict(frappe.ValidationError):
	def __init__(self, message, details=None):
		super().__init__(message)
		self.details = details or []


def norm(value):
	"""Comparable form. Empty values (None, '', 0) count as the same."""
	if value in (None, "", 0, "0"):
		return ""
	if isinstance(value, bool | int | float | Decimal):
		return repr(round(float(value), 9))
	return cstr(value)


def _row(doc):
	columns = doc.meta.get_valid_columns()
	return {k: _plain(doc.get(k)) for k in columns if doc.get(k) is not None}


def _plain(value):
	return value if isinstance(value, str | int | float | bool) else cstr(value)


def serialize(doc) -> dict:
	out = _row(doc)
	out["doctype"], out["name"] = doc.doctype, doc.name
	out["docstatus"] = int(doc.docstatus or 0)
	for df in doc.meta.get_table_fields():
		if not df.is_virtual:
			out[df.fieldname] = [{**_row(d), "doctype": d.doctype} for d in doc.get(df.fieldname) or []]
	return out


def _fields(old, new, tables=()):
	return {
		f: [old.get(f), new.get(f)]
		for f in sorted(old.keys() | new.keys())
		if f not in TECHNICAL_FIELDS and f not in tables and norm(old.get(f)) != norm(new.get(f))
	}


def compare(old: dict, new: dict, meta) -> dict:
	tables = [df.fieldname for df in meta.get_table_fields() if not df.is_virtual]
	out = {"fields": _fields(old, new, tables), "tables": {}}
	for field in tables:
		before = {r["name"]: r for r in old.get(field) or []}
		after = {r["name"]: r for r in new.get(field) or []}
		change = {
			"add": [r for n, r in after.items() if n not in before],
			"remove": [n for n in before if n not in after],
			"change": {n: d for n in after if n in before and (d := _fields(before[n], after[n]))},
		}
		if any(change.values()):
			out["tables"][field] = change
	return out


def is_empty(diff) -> bool:
	return not diff["fields"] and not diff["tables"]


def _merge_fields(target, changes, force, conflicts, where):
	for field, (base, new) in changes.items():
		df = target.meta.get_field(field)
		if not df:
			continue
		current = target.get(field)
		if force or norm(current) in (norm(base), norm(new)):
			target.set(field, new)
		elif df.read_only or df.hidden or df.no_copy:
			continue  # calculated by the server; its own value stands
		else:
			conflicts.append(
				{"field": f"{where}{df.label or field}", "yours": cstr(new), "main": cstr(current), "before": cstr(base)}
			)


def merge(doc, diff, force=False):
	"""Apply `diff` to `doc`. Two people changing different fields is not a conflict."""
	conflicts = []
	_merge_fields(doc, diff["fields"], force, conflicts, "")
	for field, change in diff["tables"].items():
		rows = {r.name: r for r in doc.get(field) or []}
		label = doc.meta.get_label(field)
		for name, changes in change["change"].items():
			if name in rows:
				_merge_fields(rows[name], changes, force, conflicts, f"{label} row {rows[name].idx}: ")
			else:
				conflicts.append({"field": f"{label}: row deleted on the main site", "yours": str(changes), "main": ""})
		for name in change["remove"]:
			if name in rows:
				doc.remove(rows[name])
		for row in change["add"]:
			if row["name"] not in rows:
				doc.append(field, {k: v for k, v in row.items() if k != "idx"})
		for i, row in enumerate(doc.get(field) or [], 1):
			row.idx = i
	if conflicts:
		raise SyncConflict("Someone changed the same fields on the main site", conflicts)
