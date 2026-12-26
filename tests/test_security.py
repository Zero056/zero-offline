from lab import *
import copy
URL = os.environ.get("LAB_URL", "http://127.0.0.1:8102") + "/api/method/offline_sync.api."
on(PC); conf = frappe.conf; good = f"{conf.offline_device_code}:{conf.offline_device_token}"; apps = json.dumps(config.app_versions())
def call(m, key=good, a=apps, **d):
	return requests.post(URL + m, json=d, headers={"Host": MAIN, "X-Offline-Device": key, "X-Offline-Apps": a})
def op(user="cashier@lab.test", action="insert", dt="Customer", name="X", payload=None, **k):
	return {"op_id": frappe.generate_hash(length=30), "user": user, "action": action, "ref_doctype": dt, "ref_name": name, "op_time": str(frappe.utils.now()), "elevated": 0, "payload": payload or {}, **k}
def push(o): return call("push", ops=[o]).json()["message"][0]
with scenario("Access"):
	check("no key refused", call("manifest", key="").status_code in (401, 403)); check("wrong key refused", call("pull", key=CODE.strip("-") + ":nope", cursor=0).status_code in (401, 403))
	check("version mismatch stops sync", "Update needed" in call("pull", a="{}", cursor=0).text)
	r = push(op(user="Administrator", payload={"doc": {"doctype": "Customer", "name": "Evil", "customer_name": "Evil"}})); check("cannot act as Administrator", r["status"] == "Failed" and "may not act" in r["error"], r)
	r = push(op(dt="Role", name="Evil Role", payload={"doc": {"doctype": "Role", "name": "Evil Role", "role_name": "Evil Role"}})); check("user permissions enforced", r["status"] == "Failed", r)
	r = push(op(dt="Role", name="Evil Role", elevated=1, payload={"flags": {"ignore_permissions": 1}, "doc": {"doctype": "Role", "name": "Evil Role", "role_name": "Evil Role"}})); check("skipping permissions needs approval", r["status"] == "Needs Approval", r)
	r = push(op(dt="Item", action="set_value", name="TIRE-1", elevated=1, payload={"changes": {"TIRE-1": {"standard_rate": [1000, 1]}}})); print("  set_value on own-permission item:", r["status"])
	r = push(op(dt="User", action="set_value", name="cashier@lab.test", elevated=1, payload={"changes": {"cashier@lab.test": {"user_type": ["System User", "x"], "enabled": [1, 0]}}})); check("cannot write protected user fields", r["status"] != "Synced", r)
	r = push(op(dt="File", name="f1", payload={"content": "PD9waHA=", "doc": {"doctype": "File", "name": "f1", "file_name": "../../site_config.json", "file_url": "/files/../../site_config.json"}})); check("file path escape blocked", r["status"] != "Synced" , r)
	users = call("snapshot", doctype="User").json()["message"]["rows"]; check("no user secrets sent", all("api_key" not in u and "reset_password_key" not in u for u in users))
	auth = call("logins").json()["message"]; check("only own password hash", [a["name"] for a in auth] == ["cashier@lab.test"], auth)
	check("staff records not sent", call("snapshot", doctype="Employee").status_code == 403)
	check("excluded table not readable", call("snapshot", doctype="Offline Device").status_code == 403)
	check("SQL in doctype name refused", call("snapshot", doctype="User` WHERE 1=1 -- ").status_code == 403)
with scenario("Disabled device"):
	on(MAIN, "Administrator"); from offline_sync.api import approve
	n = frappe.db.get_value("Offline Sync Operation", {"status": "Needs Approval", "ref_doctype": "Role"}); r = approve(n); check("approved action applied", r["status"] == "Synced" and frappe.db.exists("Role", "Evil Role"), r)
	frappe.db.set_value("Offline Device", CODE.strip("-"), "enabled", 0); frappe.db.commit(); check("disabled device refused", call("pull", cursor=0).status_code in (401, 403))
finish()
