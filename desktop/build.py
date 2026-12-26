"""Trims the prepared program folder, checks its size and writes the installer script.

usage: build.py <build folder> <version> <package name, such as v16>
Packages with different names can be installed side by side on one PC.
Afterwards: ISCC.exe <build folder>/installer.iss
"""
import warnings

warnings.simplefilter("ignore")
import compileall
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / sys.argv[1]
STAGE = BUILD / "stage"
LIMIT_MB = 2000
SITE = STAGE / "python" / "Lib" / "site-packages"
# Text recognition and AI helpers. They serve server-side AI features that need internet anyway.
NOT_NEEDED = ["cv2", "rapidocr", "onnxruntime", "hf_xet", "pip", "jedi", "googleapiclient/discovery_cache/documents"]


def size(path):
	return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 2**20


def slim():
	"""Fewer files make the installation much faster: Windows checks every one of them."""
	for f in SITE.rglob("*.pyi"):
		f.unlink()
	for folder in [d for d in SITE.rglob("tests") if d.is_dir()]:
		shutil.rmtree(folder, ignore_errors=True)
	for name in ("test", "idlelib", "turtledemo", "ensurepip"):
		shutil.rmtree(SITE.parent / name, ignore_errors=True)
	for package in SITE.iterdir():
		if package.is_dir() and package.name not in ("numpy", "scipy", "pandas"):
			sources = [f for f in package.rglob("*.py")]
			if len(sources) > 250:
				# Large generated libraries keep only the compiled form.
				compileall.compile_dir(package, quiet=2, workers=os.cpu_count() // 2, legacy=True, force=True)
				for f in sources:
					if f.with_suffix(".pyc").exists():
						f.unlink()
				for cache in list(package.rglob("__pycache__")):
					shutil.rmtree(cache)


def main(version, name):
	for folder in NOT_NEEDED:
		shutil.rmtree(SITE / folder, ignore_errors=True)
	shutil.rmtree(STAGE / "app", ignore_errors=True)
	shutil.copytree(ROOT / "app", STAGE / "app", ignore=shutil.ignore_patterns("__pycache__"))
	target = STAGE / "bench" / "apps" / "offline_sync"
	shutil.rmtree(target, ignore_errors=True)
	shutil.copytree(ROOT.parent / "offline_sync", target / "offline_sync", ignore=shutil.ignore_patterns("__pycache__"))
	for po in (STAGE / "bench" / "apps").rglob("*.po"):
		po.unlink()  # translation sources; the compiled ones are in bench/locale
	slim()
	# Where Python finds the apps.
	apps = STAGE / "bench" / "apps"
	folders = [a for a in sorted(apps.iterdir()) if a.is_dir()] + [p for p in [apps / "frappe" / "frappe" / "flow" / "harness" / "src"] if p.exists()]
	(SITE / "bench_apps.pth").write_text("".join("../../../" + f.relative_to(STAGE).as_posix() + "\n" for f in folders))
	(STAGE / "version.json").write_text(json.dumps({"version": version, "built": int(time.time())}))
	# Compiled here once, so the first start is quick and the size on disk is final.
	for folder in (STAGE / "python" / "Lib", STAGE / "bench" / "apps", STAGE / "app"):
		compileall.compile_dir(folder, quiet=2, workers=os.cpu_count() // 2, invalidation_mode=compileall.py_compile.PycInvalidationMode.UNCHECKED_HASH)
	parts = {p.name: round(size(p)) for p in STAGE.iterdir() if p.is_dir()}
	total = sum(parts.values())
	print(parts, "total", total, "MB,", sum(1 for f in STAGE.rglob("*") if f.is_file()), "files")
	if total > LIMIT_MB:
		sys.exit(f"Larger than {LIMIT_MB} MB")
	script = (ROOT / "installer.iss").read_text(encoding="utf-8").replace("{#VERSION}", version).replace("{#STAGE}", str(STAGE)).replace("{#NAME}", name)
	(BUILD / "installer.iss").write_text(script, encoding="utf-8-sig")


if __name__ == "__main__":
	main(*sys.argv[2:4])
