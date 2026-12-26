"""Registers a PC as the cashier and builds its site from the main site."""
import json, os, sys, time
import frappe
site, main = os.environ.get("LAB_PC", "pc1.test"), os.environ.get("LAB_MAIN", "main.test")
frappe.init(main, sites_path=".")  # only so that helpers can be imported
from offline_sync import patching, client
patching.apply()
r = client.sign_in(os.environ.get("LAB_URL", "http://127.0.0.1:8102"), "cashier@lab.test", "Lab-pass-9041!", site, host=main); print("registered", r["device_code"], r["apps"])
t = time.time(); stage = {}
client.create_site(site, r, {"host": "127.0.0.1", "port": int(os.environ["LAB_DB_PORT"]), "user": "root", "password": open(sys.argv[1]).read().strip()}, progress=lambda s, i, n: stage.setdefault(s, time.time()))
print("built in", round(time.time() - t, 1), "s; structure", round(stage.get("data", 0) - stage.get("structure", 0), 1), "s")
print("sync", client.sync(), {k: frappe.db.count(k) for k in ("Item", "Customer", "Bin", "GL Entry", "Account")})
