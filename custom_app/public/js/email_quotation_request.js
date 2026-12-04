frappe.ui.form.on("Email Quotation Request", {
	refresh(frm) {
		if (!frm.is_new() && frm.doc.communication) {
			frm.add_custom_button(__("View Original Email"), () => {
				frappe.set_route("Form", "Communication", frm.doc.communication);
			});
		}
		if (
			!frm.is_new() &&
			["Pending Review", "Approved"].includes(frm.doc.processing_status) &&
			(frappe.user.has_role("Sales Manager") || frappe.user.has_role("System Manager"))
		) {
			frm.add_custom_button(__("Approve and Create Draft Quotation"), async () => {
				const result = await frappe.call({
					method: "custom_app.email_classification.approve_request",
					args: { request_name: frm.doc.name },
				});
				await frm.reload_doc();
				if (result.message?.quotation) {
					frappe.show_alert({ message: __("Draft Quotation created"), indicator: "green" });
					frappe.set_route("Form", "Quotation", result.message.quotation);
				}
			});
			frm.add_custom_button(__("Reject Request"), () => {
				frappe.prompt(
					[{ fieldname: "reason", fieldtype: "Small Text", label: __("Rejection Reason"), reqd: 1 }],
					async (values) => {
						await frappe.call({
							method: "custom_app.email_classification.reject_request",
							args: { request_name: frm.doc.name, reason: values.reason },
						});
						await frm.reload_doc();
					},
					__("Reject Email Quotation Request"),
					__("Reject"),
				);
			}, __("Actions"));
		}
	},
});
