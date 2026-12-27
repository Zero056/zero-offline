"""Starts and stops the private database, cache and services of one site on this PC."""

import ctypes
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path

PROGRAM = Path(os.environ.get("OFFLINE_PROGRAM") or Path(__file__).resolve().parent.parent)
HOME = Path(os.environ.get("OFFLINE_HOME") or Path(os.environ["LOCALAPPDATA"]) / "OfflineDesktop")
NO_WINDOW = subprocess.CREATE_NO_WINDOW


def slug(address):
	"""A safe folder name for a site address."""
	host = re.sub(r"^https?://", "", address.strip().lower()).strip("/")
	return re.sub(r"[^a-z0-9.\-]+", "_", host)


def free_port():
	with socket.socket() as s:
		s.bind(("127.0.0.1", 0))
		return s.getsockname()[1]


def remove_folder(path):
	if os.path.isjunction(path):
		os.rmdir(path)  # only the link, from versions before 0.2.0
	elif path.exists():
		shutil.rmtree(path)


def link_or_copy(source, target):
	try:
		os.link(source, target)
	except OSError:  # the user's folder is on another drive
		shutil.copyfile(source, target)


class Job:
	"""Windows closes everything in this group when the program ends, even if it crashes."""

	def __init__(self):
		from ctypes import wintypes

		class Basic(ctypes.Structure):
			_fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("c", ctypes.c_size_t),
				("d", ctypes.c_size_t), ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

		class Extended(ctypes.Structure):
			_fields_ = [("Basic", Basic), ("io", ctypes.c_uint64 * 6), ("m", ctypes.c_size_t * 4)]

		self.k = ctypes.WinDLL("kernel32", use_last_error=True)
		self.k.CreateJobObjectW.restype = wintypes.HANDLE
		self.k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
		self.k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
		self.handle = self.k.CreateJobObjectW(None, None)
		info = Extended()
		info.Basic.LimitFlags = 0x2000  # kill on close
		self.k.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info))

	def add(self, process):
		self.k.AssignProcessToJobObject(self.handle, int(process._handle))


class Runtime:
	def __init__(self, address):
		self.address, self.site = address, slug(address)
		self.home = HOME / self.site
		self.sites, self.logs = self.home / "sites", self.home / "logs"
		self.job, self.processes, self.files = Job(), {}, []
		self.settings_file = self.home / "settings.json"
		self.settings = json.loads(self.settings_file.read_text()) if self.settings_file.exists() else {}
		self.web_port = None

	@property
	def ready(self):
		return bool(self.settings.get("ready"))

	def save(self, **values):
		self.settings.update(values)
		part = self.settings_file.with_suffix(".part")
		part.write_text(json.dumps(self.settings, indent=1))
		os.replace(part, self.settings_file)

	def _log(self, name):
		path = self.logs / f"{name}.log"
		if path.exists() and path.stat().st_size > 5_000_000:
			os.replace(path, path.with_suffix(".old.log"))
		f = open(path, "ab")
		self.files.append(f)
		return f

	def _start(self, name, args, **kwargs):
		log = self._log(name)
		process = subprocess.Popen([str(a) for a in args], stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=NO_WINDOW, **kwargs)
		self.job.add(process)
		self.processes[name] = process
		return process

	# ------------------------------------------------------------ files

	def prepare(self):
		for folder in (self.sites / "assets", self.logs, self.home / "redis"):
			folder.mkdir(parents=True, exist_ok=True)
		apps = PROGRAM / "bench" / "apps"
		names = (PROGRAM / "bench" / "apps.txt").read_text().split()
		(self.sites / "apps.txt").write_text("\n".join(names) + "\n")
		self._assets({name: apps / name / name / "public" for name in names} | {"locale": PROGRAM / "bench" / "locale"})
		for name in ("assets.json", "assets-rtl.json"):
			if (PROGRAM / "bench" / name).exists():
				shutil.copyfile(PROGRAM / "bench" / name, self.sites / "assets" / name)

	def _assets(self, sources):
		"""Gives the site its own view of the program's scripts, styles and pictures.

		Folder links would be simpler, but Windows refuses to follow them in a program that an
		installer started (WinError 448). Hard links are ordinary files and take no extra space."""
		stamp = self.sites / "assets" / "made_from.txt"
		current = (PROGRAM / "version.json").read_text() + str(PROGRAM)
		if stamp.exists() and stamp.read_text(encoding="utf-8") == current:
			return
		stamp.unlink(missing_ok=True)
		for name, source in sources.items():
			remove_folder(self.sites / "assets" / name)
			if source.exists():
				shutil.copytree(source, self.sites / "assets" / name, copy_function=link_or_copy)
		stamp.write_text(current, encoding="utf-8")

	# ------------------------------------------------------------ services

	def start_database(self):
		data, bin_ = self.home / "mysql", PROGRAM / "mariadb" / "bin"
		if not self.settings.get("db_password"):
			if data.exists():
				shutil.rmtree(data)  # left over from a first setup that did not finish
			password = secrets.token_hex(16)
			try:
				result = subprocess.run([str(bin_ / "mariadb-install-db.exe"), f"--datadir={data}", f"--password={password}"],
					capture_output=True, text=True, creationflags=NO_WINDOW, timeout=180)
			except subprocess.TimeoutExpired:
				raise RuntimeError("The local database could not be created in time. Security software on this PC may be holding the program back.") from None
			if result.returncode:
				raise RuntimeError("The local database could not be created: " + (result.stdout + result.stderr)[-500:])
			(data / "my.ini").unlink(missing_ok=True)
			self.save(db_password=password)
		self.db_port = free_port()
		# A database server clears its temp folder when it starts, so two sites must not share one.
		temp = self.home / "tmp"
		temp.mkdir(exist_ok=True)
		self._start("database", [bin_ / "mariadbd.exe", "--no-defaults", f"--datadir={data}", f"--tmpdir={temp}", f"--port={self.db_port}",
			"--bind-address=127.0.0.1", "--character-set-server=utf8mb4", "--collation-server=utf8mb4_unicode_ci",
			"--innodb-snapshot-isolation=0", "--lower-case-table-names=2", "--innodb-buffer-pool-size=256M", "--max-allowed-packet=64M", "--skip-log-bin", "--console"])
		self._wait(self.db_port, "database", 60)

	def start_cache(self):
		self.redis_port = free_port()
		self._start("cache", [PROGRAM / "redis" / "redis-server.exe", "--port", self.redis_port, "--bind", "127.0.0.1",
			"--save", "", "--appendonly", "no", "--maxmemory", "200mb", "--maxmemory-policy", "volatile-lru"], cwd=self.home / "redis")
		self._wait(self.redis_port, "cache", 20)

	def configure(self):
		redis = f"redis://127.0.0.1:{self.redis_port}"
		self.web_port = free_port()
		config = {"redis_cache": redis, "redis_queue": redis, "redis_socketio": redis, "webserver_port": self.web_port,
			"socketio_port": self.web_port, "default_site": self.site, "serve_default_site": True, "background_workers": 1}
		(self.sites / "common_site_config.json").write_text(json.dumps(config, indent=1))
		path = self.sites / self.site / "site_config.json"
		if path.exists():
			site = json.loads(path.read_text())
			site.update(db_port=self.db_port, host_name=f"http://127.0.0.1:{self.web_port}")
			part = path.with_suffix(".part")
			part.write_text(json.dumps(site, indent=1))
			os.replace(part, path)

	def start_base(self):
		self.prepare()
		self.start_database()
		self.start_cache()
		self.configure()

	def _python(self, name, *args):
		env = {**os.environ, "PYTHONUTF8": "1", "FRAPPE_BENCH_ROOT": str(PROGRAM / "bench"), "PYTHONPATH": str(Path(__file__).parent)}
		return self._start(name, [PROGRAM / "python" / "python.exe", Path(__file__).with_name("serve.py"), *args], cwd=self.sites, env=env)

	def start_services(self):
		self._python("web", "web", self.site, self.web_port)
		self._wait(self.web_port, "web", 90)
		self._python("worker", "worker", self.site)
		self._python("sync", "sync", self.site)

	def watch(self):
		"""Restart a part that stopped. Called regularly by the window."""
		for name in ("web", "worker", "sync"):
			process = self.processes.get(name)
			if process and process.poll() is not None:
				self._python(name, name, self.site, *([self.web_port] if name == "web" else []))

	def _wait(self, port, name, seconds):
		end = time.time() + seconds
		while time.time() < end:
			if self.processes[name].poll() is not None:
				break
			with socket.socket() as s:
				s.settimeout(0.5)
				if s.connect_ex(("127.0.0.1", port)) == 0:
					return
			time.sleep(0.2)
		raise RuntimeError(f"The {name} did not start. Details: {self.logs / (name + '.log')}")

	def stop(self):
		for name in ("sync", "worker", "web", "cache"):
			if process := self.processes.pop(name, None):
				process.terminate()
		if process := self.processes.pop("database", None):
			env = {**os.environ, "MYSQL_PWD": self.settings["db_password"]}
			try:
				subprocess.run([str(PROGRAM / "mariadb" / "bin" / "mariadb-admin.exe"), "--no-defaults", "-uroot", "-h127.0.0.1", f"-P{self.db_port}", "shutdown"],
					env=env, capture_output=True, creationflags=NO_WINDOW, timeout=30)
				process.wait(30)
			except subprocess.TimeoutExpired:
				process.terminate()
		for f in self.files:
			f.close()
		self.files = []

	# ------------------------------------------------------------ first setup

	def setup(self, user, password, progress=None):
		"""Signs in at the main site and builds the local copy."""
		import win_compat  # noqa: F401

		os.chdir(self.sites)
		import frappe

		if self.site in os.listdir(".") and not (self.sites / self.site / "site_config.json").exists():
			shutil.rmtree(self.sites / self.site)
		from offline_sync import client

		registration = client.sign_in(self.address, user, password, socket.gethostname(), host=os.environ.get("OFFLINE_MAIN_HOST"))
		db = {"host": "127.0.0.1", "port": self.db_port, "user": "root", "password": self.settings["db_password"]}
		client.create_site(self.site, registration, db, progress)
		frappe.destroy()
		self.configure()
		self.save(ready=True, address=self.address)

	def shortcuts(self):
		"""Once per site. A shortcut the user deleted stays deleted, and trouble here never stops the program."""
		if self.settings.get("shortcuts"):
			return
		try:
			create_shortcuts(self.address)
			self.save(shortcuts=True)
		except Exception:
			traceback.print_exc()


def create_shortcuts(address):
	"""A desktop and a Start menu shortcut that carry the name of the site.

	Made without starting another program: security software may hold a script for as long as it likes."""
	from ctypes import wintypes

	label = re.sub(r'[<>:"/\\|?*]+', " ", re.sub(r"^https?://", "", address)).strip()
	ole, shell = ctypes.OleDLL("ole32"), ctypes.OleDLL("shell32")

	def guid(text):
		value = (ctypes.c_byte * 16)()
		ole.CLSIDFromString(ctypes.c_wchar_p(text), value)
		return value

	def call(this, index, *args):
		"""Calls a method of a Windows object by its place in the object's method table."""
		table = ctypes.cast(this, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
		kinds = [type(a) if isinstance(a, ctypes._SimpleCData) else ctypes.c_void_p for a in args]
		return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *kinds)(table[index])(this, *args)

	text = ctypes.c_wchar_p
	ole.CoInitialize(None)
	try:
		for place in (0x10, 0x02):  # the desktop, the programs in the Start menu
			folder = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
			shell.SHGetFolderPathW(None, place, None, 0, folder)
			path = Path(folder.value) / f"{label}.lnk"
			link, file = ctypes.c_void_p(), ctypes.c_void_p()
			ole.CoCreateInstance(guid("{00021401-0000-0000-C000-000000000046}"), None, 1, guid("{000214F9-0000-0000-C000-000000000046}"), ctypes.byref(link))
			try:
				call(link, 7, text(label))  # SetDescription
				call(link, 9, text(str(PROGRAM)))  # SetWorkingDirectory
				call(link, 11, text(f'"{Path(__file__).with_name("main.py")}" --site "{address}"'))  # SetArguments
				call(link, 17, text(str(PROGRAM / "app" / "icon.ico")), ctypes.c_int(0))  # SetIconLocation
				call(link, 20, text(str(PROGRAM / "python" / "pythonw.exe")))  # SetPath
				call(link, 0, guid("{0000010B-0000-0000-C000-000000000046}"), ctypes.byref(file))  # as a file
				try:
					call(file, 6, text(str(path)), ctypes.c_int(1))  # Save
				finally:
					call(file, 2)
			finally:
				call(link, 2)  # Release
			# The uninstaller removes what is listed here.
			with open(PROGRAM / "shortcuts.txt", "a", encoding="mbcs", errors="replace") as f:
				f.write(f"{path}\n")
	finally:
		ctypes.windll.ole32.CoUninitialize()
	return label
