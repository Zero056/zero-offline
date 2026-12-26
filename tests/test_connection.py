"""The notice must be right whatever happens to the connection."""
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from lab import *


def fake(code, body, kind="text/html"):
	class H(BaseHTTPRequestHandler):
		def do_GET(self):
			self.rfile.read(int(self.headers.get("Content-Length") or 0)); self.send_response(code); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
		do_POST = do_GET
		def log_message(self, *a): pass
	s = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
	return f"http://127.0.0.1:{s.server_port}"


with scenario("The user is told the truth about the connection"):
	on(PC); real = frappe.conf.offline_main_url; frappe.cache().delete_value(client.CONNECTION)
	check("main site there: online", client.Remote().reachable() and sync()["status"] == "ok" and client.status()["online"])
	for name, url in {"no network": "http://127.0.0.1:9", "Wi-Fi login page": fake(200, b"<html>Please log in</html>"), "dead proxy (502)": fake(502, b"Bad Gateway"), "maintenance (503)": fake(503, b"{}", "application/json")}.items():
		frappe.conf.offline_main_url = url
		r = sync(); check(f"{name}: offline", not client.Remote().reachable() and r["status"] == "offline" and client.status()["online"] is False, r)
	frappe.conf.offline_main_url = real
	client.note_connection(False); check("notice turns on without waiting for a sync", client.status()["online"] is False)
	check("return is noticed once", client.note_connection(True) is True and client.note_connection(True) is False and client.status()["online"] is True)
	frappe.cache().delete_value(client.CONNECTION); check("back to normal", sync()["status"] == "ok" and client.status()["online"])

with scenario("Being active is not a change to review"):
	on(PC); n = len(ops()); frappe.db.set_value("User", "cashier@lab.test", "last_active", frappe.utils.now()); frappe.db.commit()
	on(MAIN, "Administrator"); frappe.db.set_value("User", "cashier@lab.test", "last_active", "2026-01-01 00:00:00"); frappe.db.commit()
	on(PC); r = sync(); check("nothing recorded", r["status"] == "ok" and not ops(ref_doctype="User"), ops(ref_doctype="User"))

finish()
