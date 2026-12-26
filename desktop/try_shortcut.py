"""Developer check: makes, reads back and removes the shortcuts of a made-up site."""
import os, sys, tempfile, threading, time
from pathlib import Path
os.environ["OFFLINE_PROGRAM"] = tempfile.mkdtemp(prefix="Offline ملف ")
sys.path.insert(0, str(Path(__file__).with_name("app")))
import runtime
address, t = "https://shortcut-check.test:8443", time.time()
work = threading.Thread(target=runtime.create_shortcuts, args=(address,)); work.start(); work.join(20)
print("done:", not work.is_alive(), round(time.time() - t, 2), "s")
listed = (runtime.PROGRAM / "shortcuts.txt").read_text(encoding="mbcs").splitlines()
for f in listed: print(f, Path(f).exists())
print("LIST=" + "|".join(listed))
