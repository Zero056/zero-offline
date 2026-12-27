"""Tracks the outermost action so that everything it causes counts as one operation."""

from contextlib import contextmanager

import frappe


class Context:
	def __init__(self, mode, op_id=None, names=None):
		self.mode = mode  # "capture", "replay" or "suppress"
		self.op_id = op_id
		self.root = None
		self.state = None
		self.names = []  # names given to nested documents, in order
		self.rows = set()  # those of them that belong to rows of the root document
		self.queue = {}
		for doctype, name in names or []:
			self.queue.setdefault(doctype, []).append(name)

	def take_name(self, doctype):
		queue = self.queue.get(doctype)
		return queue.pop(0) if queue else None


def current() -> Context | None:
	return getattr(frappe.local, "offline_ctx", None)


@contextmanager
def activate(ctx, op_tag=None):
	previous = current()
	frappe.local.offline_ctx = ctx
	if op_tag:
		frappe.db.sql("SET @offline_op = %s", op_tag)
	try:
		yield ctx
	finally:
		frappe.local.offline_ctx = previous
		if op_tag:
			frappe.db.sql("SET @offline_op = NULL")


@contextmanager
def frozen_time(moment):
	previous = getattr(frappe.local, "offline_now", None)
	frappe.local.offline_now = moment
	try:
		yield
	finally:
		frappe.local.offline_now = previous
