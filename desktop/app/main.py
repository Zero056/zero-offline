"""The desktop program: one window per site.

main.py --site "https://erp.example.com"   opens that site, setting it up the first time.
main.py                                    asks which site.
"""

import argparse
import ctypes
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("PYTHONUTF8", "1")

import win_compat  # noqa: E402, F401
import webview  # noqa: E402

import runtime  # noqa: E402


def label(address):
	return address.split("://", 1)[-1].strip("/") or "Offline"


def already_open(title):
	"""One window per site: a second start brings the open one to the front."""
	mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "OfflineDesktop:" + runtime.slug(title))
	if ctypes.windll.kernel32.GetLastError() != 183:
		already_open.handle = mutex
		return False
	window = ctypes.windll.user32.FindWindowW(None, title)
	if window:
		ctypes.windll.user32.ShowWindow(window, 9)
		ctypes.windll.user32.SetForegroundWindow(window)
	return True


class Bridge:
	"""Functions the setup page may call."""

	def __init__(self, program):
		self._program = program

	def start(self, address, user, password):
		threading.Thread(target=self._program.first_setup, args=(address, user, password), daemon=True).start()


class Program:
	def __init__(self, address):
		self.address, self.runtime, self.window, self.closing = address, None, None, False

	def tell(self, function, *args):
		self.window.evaluate_js(f"{function}({', '.join(json.dumps(a) for a in args)})")

	def begin(self):
		self.window.events.loaded.wait(20)
		if self.address:
			self.runtime = runtime.Runtime(self.address)
			if self.runtime.ready:
				return self.open_site()
		self.tell("askLogin", self.address or "")

	def first_setup(self, address, user, password):
		try:
			address = address.strip().rstrip("/")
			if "://" not in address:
				address = "https://" + address
			if label(address) != label(self.address or "") and already_open(label(address)):
				raise RuntimeError("This site is already open on this PC")
			self.address = address
			if self.runtime:
				self.runtime.stop()
			self.runtime = runtime.Runtime(address)
			if not self.runtime.ready:
				self.tell("progress", "Preparing this PC", 5)
				self.runtime.start_base()
				self.tell("progress", "Signing in", 10)

				def show(step, i, total):
					start, size = (12, 38) if step == "structure" else (50, 45)
					self.tell("progress", "Copying your site", int(start + size * i / max(total, 1)))

				self.runtime.setup(user, password, show)
			self.window.set_title(label(address))
			self.open_site((user, password))
		except Exception as e:
			traceback.print_exc()
			if self.runtime and not self.runtime.ready:
				self.runtime.stop()
			self.tell("failed", friendly(e))

	def open_site(self, login=None):
		try:
			self.tell("progress", "Opening", 97)
			if "database" not in self.runtime.processes:
				self.runtime.start_base()
			self.runtime.start_services()
			threading.Thread(target=self.runtime.shortcuts, daemon=True).start()
		except Exception as e:
			traceback.print_exc()
			self.runtime.stop()
			return self.tell("failed", friendly(e))
		home = f"http://127.0.0.1:{self.runtime.web_port}"
		self.window.events.loaded.clear()
		self.window.load_url(home + ("/login" if login else "/app"))
		if login and self.window.events.loaded.wait(60):
			body = json.dumps({"usr": login[0], "pwd": login[1]})
			self.window.evaluate_js(
				f"fetch('/api/method/login', {{method: 'POST', headers: {{'Content-Type': 'application/json'}}, body: {json.dumps(body)}}})"
				".then(() => { location.href = '/app'; });0"
			)
		while not self.closing:
			time.sleep(5)
			if not self.closing:
				self.runtime.watch()

	def close(self):
		self.closing = True
		if self.runtime:
			self.runtime.stop()


def friendly(error):
	import requests

	if isinstance(error, requests.RequestException):
		return "The site could not be reached. Check the address and your internet connection. The first setup needs internet."
	return str(error) or type(error).__name__


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument("--site", default="")
	address = parser.parse_args().site.strip()
	logs = runtime.HOME / "program"
	logs.mkdir(parents=True, exist_ok=True)
	# An installer hands over the null device, which claims to be a terminal.
	if sys.stdout is None or not sys.stdout.isatty() or Path(sys.executable).stem.lower() == "pythonw":
		sys.stdout = sys.stderr = open(logs / "program.log", "a", encoding="utf-8", buffering=1)
	title = label(address)
	if address and already_open(title):
		return
	program = Program(address)
	program.window = webview.create_window(title, str(HERE / "setup.html"), js_api=Bridge(program), width=1280, height=820, min_size=(900, 600))
	webview.settings["ALLOW_DOWNLOADS"] = True
	webview.start(program.begin, private_mode=False, storage_path=str(logs / "browser" / runtime.slug(title)), icon=str(HERE / "icon.ico"))
	program.close()


if __name__ == "__main__":
	main()
