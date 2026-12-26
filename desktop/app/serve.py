"""Background parts of the desktop program: serve.py <web|worker|sync> <site> [port]. Runs in the sites folder."""

import os
import random
import sys
import threading
import time

import win_compat  # noqa: F401  (must come before frappe)

import frappe

import win_frappe


def web(site, port):
	import frappe.app

	frappe.app._site = site
	try:
		os.environ["FRAPPE_SERVE_ASSETS"] = "1"
		from frappe.asgi import application  # version 16: pages and live updates together
	except ImportError:
		from waitress import serve

		app = getattr(frappe.app, "application_with_statics", None)
		serve(app() if app else frappe.app.application, host="127.0.0.1", port=port, threads=8)
		return
	import uvicorn

	uvicorn.run(application, host="127.0.0.1", port=port, log_level="warning", access_log=False)


def worker(site):
	from frappe.utils.background_jobs import get_queues_timeout, get_queue
	from rq import SimpleWorker
	from rq.timeouts import TimerDeathPenalty

	class Worker(SimpleWorker):
		death_penalty_class = TimerDeathPenalty

		def _install_signal_handlers(self):
			pass

	with_site(site)
	queues = [get_queue(q) for q in ("short", "default", "long") if q in get_queues_timeout()]
	frappe.destroy()
	Worker(queues, connection=queues[0].connection).work(with_scheduler=False, logging_level="WARNING")


def with_site(site):
	frappe.init(site, sites_path=".", force=True)
	frappe.connect()


def watch_connection(site, returned):
	"""Asks the main site every few seconds whether it is there, so the user knows at once when it is not."""
	while True:
		try:
			with_site(site)
			from offline_sync import client

			remote = client.Remote()
			while True:
				# One lost answer is not a lost connection.
				online = remote.reachable() or (time.sleep(1) or remote.reachable())
				if client.note_connection(online) and online:
					returned.set()
				time.sleep(5)
		except Exception:
			import traceback

			traceback.print_exc()
			sys.stderr.flush()
			time.sleep(10)
		finally:
			frappe.destroy()


def sync(site):
	returned = threading.Event()
	threading.Thread(target=watch_connection, args=(site, returned), daemon=True).start()
	wait = 3
	while True:
		if returned.wait(wait):
			# When a whole office comes back online, the PCs should not all arrive together.
			returned.clear()
			time.sleep(random.uniform(1, 10))
		wait = 20
		try:
			with_site(site)
			from offline_sync import client, patching

			patching.apply()
			frappe.set_user("Administrator")
			result = client.sync()
			if result["status"] == "offline":
				wait = random.uniform(10, 30)
			elif result["status"] in ("error", "refused", "update_needed"):
				wait = 120
		except Exception:
			import traceback

			traceback.print_exc()
			sys.stderr.flush()
			wait = 60
		finally:
			frappe.destroy()


if __name__ == "__main__":
	what, site = sys.argv[1:3]
	win_frappe.apply()
	{"web": lambda: web(site, int(sys.argv[3])), "worker": lambda: worker(site), "sync": lambda: sync(site)}[what]()
