frappe.ui.form.on("Offline Sync Operation", {
	async refresh(frm) {
		frm.disable_save();
		const act = (method, args) =>
			frappe.xcall(method, { name: frm.doc.name, ...args }).then(() => frm.reload_doc());
		const on_pc = await frappe.xcall("offline_sync.client.status");
		if (on_pc && ["Conflict", "Failed", "Needs Approval"].includes(frm.doc.status)) {
			frm.add_custom_button(__("Try Again"), () => act("offline_sync.client.retry"));
			if (frm.doc.status === "Conflict") {
				frm.add_custom_button(__("Keep My Values"), () => act("offline_sync.client.retry", { keep_mine: true }));
			}
			frm.add_custom_button(__("Use Main Site Version"), () =>
				frappe.confirm(__("Your change to {0} will be dropped. Continue?", [frm.doc.ref_name.bold()]), () =>
					act("offline_sync.client.discard")
				)
			);
		}
		if (!on_pc && frm.doc.status === "Needs Approval") {
			frm.add_custom_button(__("Approve"), () => act("offline_sync.api.approve"));
		}
		if (frm.doc.details) {
			const cell = (v) => `<td>${frappe.utils.escape_html(String(v ?? ""))}</td>`;
			const rows = JSON.parse(frm.doc.details)
				.map((d) => `<tr>${cell(d.field)}${cell(d.before)}${cell(d.yours)}${cell(d.main)}</tr>`)
				.join("");
			frm.dashboard.add_section(
				`<table class="table table-bordered"><thead><tr><th>${__("Field")}</th><th>${__("Before")}</th>
				<th>${__("Yours")}</th><th>${__("Main Site")}</th></tr></thead><tbody>${rows}</tbody></table>`,
				__("What Changed")
			);
		}
	},
});
