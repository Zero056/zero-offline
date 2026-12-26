"""Frappe expects Linux in a few places. Import this before frappe."""

import os
import signal
import sys
import types

if sys.platform == "win32":
	# These look for register_at_fork while loading, so they must load before it is faked.
	import concurrent.futures.thread  # noqa: F401
	import logging  # noqa: F401
	import random  # noqa: F401
	import threading  # noqa: F401

	for name in ("SIGKILL", "SIGHUP", "SIGUSR1", "SIGUSR2", "SIGALRM", "SIGCHLD", "SIGQUIT"):
		if not hasattr(signal, name):
			setattr(signal, name, signal.SIGTERM)
	if not hasattr(os, "register_at_fork"):
		os.register_at_fork = lambda **kwargs: None
	if not hasattr(os, "getuid"):
		os.getuid = os.geteuid = os.getgid = lambda: 1000
	if not hasattr(os, "getloadavg"):
		os.getloadavg = lambda: (0.0, 0.0, 0.0)
	if not hasattr(os, "sched_getaffinity"):
		os.sched_getaffinity = lambda pid: set(range(os.cpu_count() or 1))

	import faulthandler

	if not hasattr(faulthandler, "register"):
		faulthandler.register = lambda *args, **kwargs: None

	resource = types.ModuleType("resource")
	resource.RUSAGE_SELF, resource.RLIMIT_AS, resource.RLIMIT_NOFILE = 0, 9, 7
	resource.getrusage = lambda who: types.SimpleNamespace(ru_maxrss=0, ru_utime=0.0, ru_stime=0.0)
	resource.getrlimit = lambda kind: (-1, -1)
	resource.setrlimit = lambda kind, limits: None
	sys.modules.setdefault("resource", resource)

	fcntl = types.ModuleType("fcntl")
	fcntl.LOCK_EX, fcntl.LOCK_SH, fcntl.LOCK_NB, fcntl.LOCK_UN = 2, 1, 4, 8
	fcntl.flock = fcntl.lockf = lambda *args: None
	sys.modules.setdefault("fcntl", fcntl)

	for name in ("pwd", "grp"):
		sys.modules.setdefault(name, types.ModuleType(name))

	import jinja2.loaders

	_split = jinja2.loaders.split_template_path
	jinja2.loaders.split_template_path = lambda template: _split(template.replace("\\", "/"))
