"""Prints the Windows package list for the given apps, pinned to the versions the main bench runs.

usage: requirements.py <bench apps folder> <pip freeze file> app [app ...]
"""
import re
import sys
import tomllib
from pathlib import Path

# Linux-only, or large machine-learning packages that only make sense on the server.
SERVER_ONLY = {"gunicorn", "argostranslate", "faster-whisper", "frappe-flow"}
# No Windows build exists for the bench's version.
REPLACE = {"mysqlclient": "mysqlclient==2.3.2", "hiredis": "hiredis>=2.4,<3"}

apps, freeze, *names = sys.argv[1:]
key = lambda s: re.split(r"[\s\[<>=~!;@]", s.strip(), maxsplit=1)[0].lower().replace("_", "-")
out = {}
for app in names:
	project = tomllib.loads((Path(apps) / app / "pyproject.toml").read_text(encoding="utf-8"))["project"]
	for line in project.get("dependencies") or []:
		if key(line) not in SERVER_ONLY:
			out[key(line)] = REPLACE.get(key(line), line)
print("\n".join(out.values()))
with open(sys.argv[2] + ".constraints", "w") as f:
	for line in Path(freeze).read_text().splitlines():
		if re.match(r"^[\w.\-]+==", line) and key(line) not in {*REPLACE, *SERVER_ONLY}:
			f.write(line.split("+")[0] + "\n")
