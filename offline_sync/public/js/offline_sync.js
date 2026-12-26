// Small sync badge on the desktop installation. On any other site it does nothing.
frappe.provide("offline_sync");

offline_sync.refresh = async function () {
	const r = await frappe.xcall("offline_sync.client.status").catch(() => null);
	if (!r) return false;
	let badge = document.getElementById("offline-sync-badge");
	if (!badge) {
		badge = document.createElement("button");
		badge.id = "offline-sync-badge";
		badge.className = "btn btn-default btn-sm";
		badge.style.cssText = "position:fixed;bottom:12px;inset-inline-end:12px;z-index:1030";
		badge.addEventListener("click", offline_sync.open);
		document.body.appendChild(badge);
	}
	const state = r.online ? (r.last_result.status === "offline" ? "returning" : r.last_result.status) : "offline";
	offline_sync.show_connection(r);
	let text = __("Synced");
	if (r.review) text = __("{0} need your review", [r.review]);
	else if (state === "update_needed") text = __("Update needed");
	else if (state === "refused") text = __("Device not accepted");
	else if (state === "offline") text = r.waiting ? __("Offline, {0} waiting", [r.waiting]) : __("Offline");
	else if (state === "returning") text = __("Connected, syncing");
	else if (state === "error") text = __("Sync problem");
	else if (r.waiting) text = __("{0} waiting", [r.waiting]);
	badge.textContent = text;
	badge.hidden = !r.online;
	badge.title = r.last_sync ? __("Last sync: {0}", [frappe.datetime.str_to_user(r.last_sync)]) : "";
	offline_sync.last = r;
	return true;
};

// A strip on every page for as long as the main site cannot be reached, and a message when that changes.
offline_sync.show_connection = function (r) {
	const was = offline_sync.last ? offline_sync.last.online : true;
	let bar = document.getElementById("offline-sync-bar");
	if (!bar) {
		const style = document.createElement("style");
		style.textContent = `
			#offline-sync-bar { position: fixed; bottom: 0; inset-inline: 0; height: 34px; z-index: 1031; display: flex; align-items: center; justify-content: center; gap: 8px; padding: 0 12px; border: 0; background: #b45309; color: #fff; font-size: 13px; font-weight: 500; white-space: nowrap; overflow: hidden; }
			#offline-sync-bar[hidden] { display: none; }
			#offline-sync-bar::before { content: ""; width: 9px; height: 9px; border-radius: 50%; border: 2px solid #fff; flex: none; }
			body.offline-sync-offline { padding-bottom: 34px; }
			body.offline-sync-offline:has(.dock) { padding-bottom: 0; }
			body.offline-sync-offline:has(.dock) :is(.main-section, .body-sidebar, .sidebar-panel), body.offline-sync-offline.dock-pinned .dock { height: calc(100dvh - 34px); min-height: 0; }
			@media print { #offline-sync-bar, #offline-sync-badge { display: none !important; } }`;
		document.head.appendChild(style);
		bar = document.createElement("button");
		bar.id = "offline-sync-bar";
		bar.setAttribute("role", "status");
		bar.addEventListener("click", offline_sync.open);
		document.body.appendChild(bar);
	}
	bar.hidden = r.online;
	document.body.classList.toggle("offline-sync-offline", !r.online);
	const text = r.waiting
		? __("You are offline. You can keep working. {0} saved on this PC, waiting to be sent.", [r.waiting])
		: __("You are offline. You can keep working. Everything is saved on this PC.");
	if (bar.textContent !== text) bar.textContent = text;
	if (was && !r.online) frappe.show_alert({ message: __("Connection lost. You are now working offline."), indicator: "orange" }, 7);
	if (!was && r.online) frappe.show_alert({ message: __("Connected again. Your work is being sent."), indicator: "green" }, 7);
};

offline_sync.open = async function () {
	if (offline_sync.last.review) {
		frappe.set_route("List", "Offline Sync Operation", { status: ["in", ["Conflict", "Failed"]] });
		return;
	}
	if (offline_sync.last.online && offline_sync.last.last_result.status === "update_needed") {
		frappe.confirm(
			__("The main site was updated. Download the new version of this program and install it over this one. Your work stays on this PC and is sent afterwards."),
			() => window.open(offline_sync.last.main_site + "/app/offline", "_blank"),
			null, __("Download")
		);
		return;
	}
	const r = await frappe.xcall("offline_sync.client.sync_now");
	const text = {
		ok: __("Everything is synced"),
		offline: __("No connection. Your work is saved on this PC."),
		busy: __("Sync is already running"),
	}[r.status];
	frappe.show_alert({ message: text || frappe.utils.escape_html(r.error), indicator: r.status === "ok" ? "green" : "orange" });
	offline_sync.refresh();
};

$(document).on("app_ready", async () => {
	if (await offline_sync.refresh()) setInterval(offline_sync.refresh, 5000);
});
