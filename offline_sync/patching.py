"""The few places where Frappe itself is extended.

Everything is a thin wrapper that calls the original. On a site without an offline role the
wrappers do nothing.
"""

import functools
import os
import sys

import frappe

from offline_sync import capture, config
from offline_sync.context import Context, activate, current

_applied = False


def _swap(module, name, make):
	"""Replace a function, also where other modules imported it by name."""
	original = getattr(module, name)
	wrapper = functools.wraps(original)(make(original))
	for mod in list(sys.modules.values()):
		space = getattr(mod, "__dict__", None)
		if isinstance(space, dict) and space.get(name) is original:
			space[name] = wrapper


def _swap_method(cls, name, make):
	if not hasattr(cls, name):
		return  # version 15 has no Document.discard
	original = getattr(cls, name)
	setattr(cls, name, functools.wraps(original)(make(original)))


def apply():
	global _applied
	if _applied:
		return
	_applied = True

	import frappe.core.doctype.file.file
	import frappe.database.database
	import frappe.integrations.doctype.webhook
	import frappe.model.base_document
	import frappe.model.delete_doc
	import frappe.model.document
	import frappe.model.naming
	import frappe.model.rename_doc
	import frappe.utils.background_jobs
	import frappe.utils.data
	import requests

	Document = frappe.model.document.Document
	Database = frappe.database.database.Database

	_swap_method(Document, "insert", lambda o: _document_method(o, inserting=True))
	_swap_method(Document, "_save", lambda o: _document_method(o, inserting=False))
	_swap_method(Document, "discard", _discard)
	_swap_method(frappe.model.base_document.BaseDocument, "db_insert", _db_write)
	_swap_method(frappe.model.base_document.BaseDocument, "db_update", _db_write)
	_swap_method(Document, "run_notifications", _main_only)
	_swap_method(Database, "set_value", _set_value)
	_swap_method(Database, "set_single_value", _set_single_value)
	_swap_method(Database, "get_next_sequence_val", _sequence)
	_swap_method(requests.Session, "send", _network)

	_swap(frappe.model.delete_doc, "delete_doc", _delete_doc)
	_swap(frappe.model.rename_doc, "rename_doc", _rename_doc)
	_swap(frappe.model.naming, "set_new_name", _set_new_name)
	_swap(frappe.model.naming, "getseries", _getseries)
	_swap(frappe.utils.data, "now_datetime", _now_datetime)
	_swap(frappe.utils.background_jobs, "enqueue", _enqueue)
	_swap(frappe.integrations.doctype.webhook, "run_webhooks", _main_only)
	_swap_method(frappe.core.doctype.file.file.File, "save_file_on_filesystem", _file_address)


def _document_method(original, inserting):
	def wrapper(self, *args, **kwargs):
		if self.flags.in_print or not capture.capturing(self.doctype):
			return original(self, *args, **kwargs)
		return capture.save(original, self, args, kwargs, inserting)

	return wrapper


def _db_write(original):
	def wrapper(self, *args, **kwargs):
		capture.before_write(self)
		return original(self, *args, **kwargs)

	return wrapper


def _discard(original):
	def wrapper(self, *args, **kwargs):
		if not capture.capturing(self.doctype):
			return original(self, *args, **kwargs)
		return capture.simple(lambda: original(self, *args, **kwargs), "discard", self.doctype, self.name, {})

	return wrapper


def _main_only(original):
	"""Emails, alerts and webhooks go out once, when the main site replays the action."""

	def wrapper(*args, **kwargs):
		if not config.is_client():
			return original(*args, **kwargs)

	return wrapper


def _network(original):
	"""Calls to outside services also happen once, on the main site."""

	def wrapper(self, request, **kwargs):
		ctx = current() if getattr(frappe.local, "site", None) else None
		if ctx and ctx.mode != "replay" and config.is_client():
			import requests

			raise requests.ConnectionError("Offline: this step runs on the main site after sync")
		return original(self, request, **kwargs)

	return wrapper


def _delete_doc(original):
	def wrapper(doctype=None, name=None, *args, **kwargs):
		doctype = doctype or frappe.form_dict.get("dt")
		name = name if name is not None else frappe.form_dict.get("dn")
		for_reload = kwargs.get("for_reload") or (len(args) > 2 and args[2])
		if for_reload or not capture.capturing(doctype):
			return original(doctype, name, *args, **kwargs)
		result = None
		elevated = kwargs.get("ignore_permissions") or kwargs.get("force") or bool(args and args[0])
		for one in name if isinstance(name, list | tuple) else [name]:
			run = functools.partial(original, doctype, one, *args, **kwargs)
			if frappe.db.exists(doctype, one):
				result = capture.simple(run, "delete", doctype, one, {}, elevated)
			else:
				result = run()
		return result

	return wrapper


def _rename_doc(original):
	def wrapper(doctype=None, old=None, new=None, *args, **kwargs):
		doc = kwargs.get("doc")
		dt, name = (doc.doctype, doc.name) if doc else (doctype, old)
		run = functools.partial(original, doctype, old, new, *args, **kwargs)
		if not capture.capturing(dt):
			return run()
		merge = kwargs.get("merge") or (len(args) > 1 and args[1])
		return capture.simple(
			run, "rename", dt, name, {"new": new, "merge": bool(merge)}, kwargs.get("ignore_permissions")
		)

	return wrapper


def _set_new_name(original):
	def wrapper(doc):
		ctx = current()
		if ctx and ctx.mode == "replay" and doc is not ctx.root:
			while name := ctx.take_name(doc.doctype):
				if not frappe.db.exists(doc.doctype, name):
					doc.name = name
					return
		original(doc)
		if ctx and ctx.mode == "capture" and doc is not ctx.root:
			ctx.names.append([doc.doctype, doc.name])
			if getattr(doc, "parent_doc", None) is ctx.root:
				ctx.rows.add((doc.doctype, doc.name))

	return wrapper


def _getseries(original):
	"""Each device counts in its own series: ACC-SINV-2026-D3-00001."""

	def wrapper(key, digits):
		if not config.is_client():
			return original(key, digits)
		prefix = f"{config.device_code()}-"
		return prefix + original(f"{key}{prefix}", digits)

	return wrapper


def _sequence(original):
	def wrapper(self, *args, **kwargs):
		value = original(self, *args, **kwargs)
		return value + int(frappe.conf.offline_device_number) * 10**9 if config.is_client() else value

	return wrapper


def _now_datetime(original):
	def wrapper():
		return getattr(frappe.local, "offline_now", None) or original()

	return wrapper


def _enqueue(original):
	"""A job started by a captured action also runs on the main site, so it is not captured again."""

	def wrapper(method, *args, **kwargs):
		ctx = current()
		if ctx and ctx.mode != "replay" and config.is_client():
			if callable(method):
				method = f"{method.__module__}.{method.__qualname__}"
			kwargs["offline_method"] = method
			method = "offline_sync.patching.run_derived"
		return original(method, *args, **kwargs)

	return wrapper


def run_derived(offline_method, **kwargs):
	with activate(Context("suppress"), "derived"):
		return frappe.call(frappe.get_attr(offline_method), **kwargs)


def _names(doctype, dn):
	if isinstance(dn, str | int):
		return [dn]
	return frappe.get_all(doctype, filters=dn, pluck="name", limit=501)


def _set_value(original):
	def wrapper(self, dt, dn, field, val=None, *args, **kwargs):
		run = functools.partial(original, self, dt, dn, field, val, *args, **kwargs)
		if dn is None or dt == dn or not capture.capturing(dt):
			return run()
		return capture.set_value(run, dt, _names(dt, dn), field if isinstance(field, dict) else {field: val})

	return wrapper


def _set_single_value(original):
	def wrapper(self, doctype, fieldname, value=None, *args, **kwargs):
		run = functools.partial(original, self, doctype, fieldname, value, *args, **kwargs)
		if not capture.capturing(doctype):
			return run()
		return capture.set_value(
			run, doctype, [doctype], fieldname if isinstance(fieldname, dict) else {fieldname: value}
		)

	return wrapper


def _file_address(original):
	"""Two PCs may both add photo.jpg, so each PC marks its files. Records already refer to the
	address the PC chose, so the main site keeps it."""

	def wrapper(self):
		ctx = current()
		if ctx and ctx.mode == "replay" and self is ctx.root and ctx.state:
			self.file_url = ctx.state
			return {"file_name": self.file_name, "file_url": self.file_url}
		tag = f"-{config.device_code()}-"
		if not config.is_client() or tag in self.file_name:
			return original(self)
		shown = self.file_name
		stem, ext = os.path.splitext(shown)
		self.file_name = f"{stem[:100]}{tag}{frappe.generate_hash(length=6)}{ext}"
		try:
			return original(self)
		finally:
			self.file_name = shown

	return wrapper
