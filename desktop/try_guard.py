"""Developer check: setting up twice with the Windows block on folder links that installers pass on (WinError 448)."""
import _winapi, ctypes, os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, os.path.join(os.environ["OFFLINE_PROGRAM"], "app"))
os.environ["OFFLINE_HOME"] = home = tempfile.mkdtemp(dir=os.environ.get("OFFLINE_HOME"))
import runtime
r = runtime.Runtime("http://guard.test"); assets = r.sites / "assets"; assets.mkdir(parents=True)
for app in ("frappe", "erpnext"):  # what versions before 0.2.0 left behind
	_winapi.CreateJunction(str(runtime.PROGRAM / "bench" / "apps" / app / app / "public"), str(assets / app))
flags = ctypes.c_uint32(1)
print("block on:", bool(ctypes.windll.kernel32.SetProcessMitigationPolicy(16, ctypes.byref(flags), 4)))
try: os.listdir(assets / "frappe"); print("PROBLEM: the block does not work, so this check proves nothing")
except OSError as e: print("old link fails as expected:", e.winerror)
for turn in ("first", "again"):
	t = time.time(); r.prepare(); print(turn, round(time.time() - t, 2), "s")
source = runtime.PROGRAM / "bench" / "apps" / "frappe" / "frappe" / "public"
want = [f.relative_to(source) for f in source.rglob("*") if f.is_file()]
print("files:", len(want), "missing:", [f for f in want if not os.path.samefile(source / f, assets / "frappe" / f)][:3])
print("program untouched:", (source / "dist").is_dir(), "| links left:", [p.name for p in assets.iterdir() if os.path.isjunction(p)])
runtime.shutil.rmtree(home)
