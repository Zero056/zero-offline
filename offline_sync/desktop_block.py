"""The panel shown in the "Offline" workspace."""

HTML = """
<div class="box" dir="auto">
  <h3 class="title"></h3>
  <p class="lead"></p>
  <button class="get" hidden></button>
  <p class="note"></p>
  <table class="devices" hidden><thead></thead><tbody></tbody></table>
</div>
"""

STYLE = """
.box { border: 1px solid var(--border-color); border-radius: 10px; padding: 24px; color: var(--text-color); background: var(--card-bg); }
.title { margin: 0 0 6px; font-size: 18px; font-weight: 600; }
.lead { margin: 0 0 16px; max-width: 65ch; line-height: 1.6; }
.get { background: var(--btn-primary, #171717); color: var(--neutral, #fff); border: 0; border-radius: 8px; padding: 10px 18px; font: inherit; font-weight: 600; cursor: pointer; }
.get:focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
.note { margin: 12px 0 0; color: var(--text-muted); font-size: 13px; }
.devices { width: 100%; margin-top: 20px; border-collapse: collapse; font-size: 13px; }
.devices th, .devices td { text-align: start; padding: 8px; border-top: 1px solid var(--border-color); }
"""

SCRIPT = """
const $ = (s) => root_element.querySelector(s);
const cell = (tag, text) => { const e = document.createElement(tag); e.textContent = text; return e; };
frappe.xcall("offline_sync.api.workspace_info").then((r) => {
  if (r.on_pc) {
    $(".title").textContent = __("This is your offline copy");
    $(".lead").textContent = __("Your work is saved on this PC and sent to the main site whenever there is a connection.");
    const n = r.status.waiting, v = r.status.review + r.status.approval;
    $(".note").textContent = __("{0} waiting to be sent, {1} need attention. Last sync: {2}", [n, v, r.status.last_sync ? frappe.datetime.str_to_user(r.status.last_sync) : __("never")]);
    const b = $(".get"); b.hidden = false; b.textContent = __("Sync Now");
    b.onclick = () => offline_sync.open();
    return;
  }
  $(".title").textContent = __("Work without internet");
  $(".lead").textContent = __("Install the desktop program on your PC. It has everything you use here, keeps working when the connection drops, and syncs by itself when it returns.");
  if (r.installer) {
    const b = $(".get"); b.hidden = false; b.textContent = __("Download for Windows");
    b.onclick = () => window.open("/api/method/offline_sync.api.download_desktop", "_self");
    $(".note").textContent = __("Version {0}, {1} MB. Windows 10 or 11, 64-bit. Sign in once with your usual user name and password.", [r.installer.version, r.installer.size]);
  } else {
    $(".note").textContent = r.enabled ? __("The desktop program has not been uploaded to this site yet.") : __("Offline work is not switched on for this site yet.");
  }
  if (r.devices.length) {
    const t = $(".devices"); t.hidden = false;
    const h = document.createElement("tr"); [__("Device"), __("Computer"), __("Last Sync"), __("Status")].forEach((x) => h.append(cell("th", x))); t.tHead.append(h);
    r.devices.forEach((d) => { const tr = document.createElement("tr"); [d.name, d.device_name, d.last_sync ? frappe.datetime.str_to_user(d.last_sync) : __("never"), d.enabled ? __("Active") : __("Disabled")].forEach((x) => tr.append(cell("td", x))); t.tBodies[0].append(tr); });
  }
});
"""
