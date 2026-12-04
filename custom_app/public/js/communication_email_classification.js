frappe.ui.form.on("Communication", {
	refresh(frm) {
		if (
			frm.doc.sent_or_received === "Received" &&
			frm.doc.communication_medium === "Email" &&
			frm.doc.custom_ai_processing_status === "Failed" &&
			(frappe.user.has_role("Sales Manager") || frappe.user.has_role("System Manager"))
		) {
			frm.add_custom_button(__("Retry AI Classification"), async () => {
				await frappe.call({
					method: "custom_app.email_classification.retry_classification",
					args: { communication_name: frm.doc.name },
				});
				frappe.show_alert({ message: __("Classification queued"), indicator: "green" });
				await frm.reload_doc();
			});
		}
	},
});
