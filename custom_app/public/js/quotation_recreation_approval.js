frappe.pages["quotation-recreation-approval"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Quotation Recreation Approval"), single_column: true });
		page.main.html(`<div class="quotation-recreation-approval"><p>${__("Customer quotation recreation requests and manager decisions")}</p><div class="request-list"></div></div>`);
	const list = page.main.find(".request-list");
	frappe.call("custom_app.quotation_recreation.get_pending_approvals").then(({ message }) => {
		if (!message || !message.length) {
			list.html(`<div class="text-muted">${__("No pending requests")}</div>`);
			return;
		}
		const table = $(`<table class="table table-bordered"><thead><tr><th>${__("Created")}</th><th>${__("Original")}</th><th>${__("Replacement")}</th><th>${__("Customer / Email")}</th><th>${__("Items")}</th><th>${__("Old Total")}</th><th>${__("New Total")}</th><th>${__("Difference")}</th><th>${__("Response")}</th><th>${__("Approval State")}</th><th>${__("Actions")}</th></tr></thead><tbody></tbody></table>`);
		message.forEach((row) => {
			const itemSummary = (row.items || []).map((item) => `${frappe.utils.escape_html(item.item_code)} × ${item.qty}: ${format_currency(item.old_rate, row.currency)} → ${format_currency(item.new_rate, row.currency)}`).join("<br>");
			const tr = $(`<tr><td>${frappe.datetime.str_to_user(row.creation)}</td><td><a href="/app/quotation/${encodeURIComponent(row.original_quotation)}">${frappe.utils.escape_html(row.original_quotation)}</a></td><td><a href="/app/quotation/${encodeURIComponent(row.replacement_quotation)}">${frappe.utils.escape_html(row.replacement_quotation)}</a></td><td>${frappe.utils.escape_html(row.customer)}<br>${frappe.utils.escape_html(row.customer_email)}</td><td>${itemSummary}</td><td>${format_currency(row.old_total, row.currency)}</td><td>${format_currency(row.new_total, row.currency)}</td><td>${format_currency(row.total_difference, row.currency)}</td><td>${row.response || "—"}<br>${frappe.datetime.str_to_user(row.customer_response_at)}</td><td>${frappe.utils.escape_html(row.approval_status)}${row.rejection_reason ? `<br>${frappe.utils.escape_html(row.rejection_reason)}` : ""}</td><td></td></tr>`);
			const actions = tr.find("td:last");
			if (row.approval_status !== "Pending") {
				table.find("tbody").append(tr);
				return;
			}
			$(`<button class="btn btn-xs btn-primary">${__("Approve and Submit")}</button>`).appendTo(actions).on("click", () => {
				frappe.confirm(__("Submit replacement quotation {0}?", [row.replacement_quotation]), () => frappe.call("custom_app.quotation_recreation.approve_request", { request_name: row.name }).then(() => frappe.pages["quotation-recreation-approval"].on_page_load(wrapper)));
			});
			$(`<button class="btn btn-xs btn-default" style="margin-left:6px">${__("Reject")}</button>`).appendTo(actions).on("click", () => {
				frappe.prompt({ fieldname: "reason", label: __("Rejection reason"), fieldtype: "Small Text", reqd: 1 }, ({ reason }) => frappe.call("custom_app.quotation_recreation.reject_request", { request_name: row.name, reason }).then(() => frappe.pages["quotation-recreation-approval"].on_page_load(wrapper)), __("Reject request"), __("Reject"));
			});
			table.find("tbody").append(tr);
		});
		list.empty().append(table);
	}).catch(() => list.html(`<div class="text-danger">${__("You need the Sales Manager or System Manager role to view this portal.")}</div>`));
};
