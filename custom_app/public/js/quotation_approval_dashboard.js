(() => {
	"use strict";

	const root = document.getElementById("quotation-approval-dashboard");
	if (!root || !window.frappe || !frappe.call) return;
	const $ = (selector) => document.querySelector(selector);
	const pageSize = 20;
	let currentPage = 1;
	let totalRows = 0;
	let activeRejectRequest = null;
	let toastTimer;

	function escapeHtml(value) {
		return String(value ?? "").replace(/[&<>"']/g, (character) => ({
			"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
		})[character]);
	}

	function currency(value, code) {
		const amount = Number(value || 0);
		try {
			return new Intl.NumberFormat(undefined, { style: "currency", currency: code || "INR", maximumFractionDigits: 2 }).format(amount);
		} catch (_error) {
			return `${escapeHtml(code || "")} ${amount.toFixed(2)}`;
		}
	}

	function dateText(value, dateOnly = false) {
		if (!value) return "—";
		const normalized = String(value).replace(" ", "T");
		const date = new Date(normalized);
		if (Number.isNaN(date.getTime())) return escapeHtml(value);
		return new Intl.DateTimeFormat(undefined, dateOnly
			? { year: "numeric", month: "short", day: "2-digit" }
			: { year: "numeric", month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" }
		).format(date);
	}

	function notify(message) {
		const node = $("#qad-toast");
		node.textContent = message;
		node.classList.add("show");
		clearTimeout(toastTimer);
		toastTimer = setTimeout(() => node.classList.remove("show"), 3600);
	}

	function showError(error) {
		const alert = $("#qad-alert");
		alert.textContent = error?.message || __("The dashboard request failed. Please try again.");
		alert.hidden = false;
	}

	async function api(method, args = {}) {
		const result = await frappe.call({ method, args });
		return result.message;
	}

	function formFilters() {
		const form = $("#qad-filters");
		const data = new FormData(form);
		return Object.fromEntries(data.entries());
	}

	async function loadSummary() {
		const data = await api("custom_app.quotation_recreation.get_dashboard_summary");
		$("#qad-total").textContent = Number(data.total_quotations || 0).toLocaleString();
		$("#qad-pending").textContent = Number(data.pending_approvals || 0).toLocaleString();
		$("#qad-approved").textContent = Number(data.approved_quotations || 0).toLocaleString();
		$("#qad-rejected").textContent = Number(data.rejected_quotations || 0).toLocaleString();
		$("#qad-awaiting").textContent = Number(data.awaiting_customer_response || 0).toLocaleString();
	}

	async function loadCompanies() {
		const rows = await api("custom_app.quotation_recreation.get_dashboard_companies");
		const select = $("#qad-filters [name=company]");
		rows.forEach((company) => {
			const option = document.createElement("option");
			option.value = company.company;
			option.textContent = company.company_name || company.company;
			select.appendChild(option);
		});
	}

	function statusBadge(row) {
		const status = row.request_status === "Awaiting Customer" ? "Awaiting Customer" : (row.approval_status || "Not Requested");
		let tone = "";
		if (status === "Pending") tone = "qad-badge-pending";
		if (status === "Approved") tone = "qad-badge-approved";
		if (status === "Rejected") tone = "qad-badge-rejected";
		if (status === "Awaiting Customer") tone = "qad-badge-awaiting";
		return `<span class="qad-badge ${tone}">${escapeHtml(status)}</span>`;
	}

	function rowHtml(row) {
		const diff = Number(row.price_difference || 0);
		const diffClass = diff > 0 ? "qad-difference-up" : (diff < 0 ? "qad-difference-down" : "");
		const quoteLink = row.replacement_quotation
			? `<a href="/app/quotation/${encodeURIComponent(row.replacement_quotation)}">${escapeHtml(row.replacement_quotation)}</a>`
			: "—";
		const originalLink = `<a href="/app/quotation/${encodeURIComponent(row.original_quotation)}">${escapeHtml(row.original_quotation)}</a>`;
		let actions = `<button class="qad-action qad-action-view" data-action="view" data-request="${escapeHtml(row.request_name)}">${__("View")}</button>`;
		if (row.approval_status === "Pending") {
			actions += `<button class="qad-action qad-action-approve" data-action="approve" data-request="${escapeHtml(row.request_name)}">${__("Approve")}</button>`;
			actions += `<button class="qad-action qad-action-reject" data-action="reject" data-request="${escapeHtml(row.request_name)}">${__("Reject")}</button>`;
		}
		return `<tr>
			<td>${quoteLink}</td><td>${originalLink}</td><td>${escapeHtml(row.customer_name)}</td><td>${escapeHtml(row.customer_email)}</td>
			<td class="qad-amount">${currency(row.old_total, row.currency)}</td><td class="qad-amount">${row.new_total == null ? "—" : currency(row.new_total, row.currency)}</td>
			<td class="qad-amount ${diffClass}">${row.new_total == null ? "—" : currency(diff, row.currency)}</td>
			<td>${escapeHtml(row.customer_response || "Pending")}</td><td>${dateText(row.creation, true)}</td><td>${statusBadge(row)}</td><td><div class="qad-actions">${actions}</div></td>
		</tr>`;
	}

	async function loadRows() {
		const loading = $("#qad-loading");
		const table = $("#qad-table");
		const empty = $("#qad-empty");
		const alert = $("#qad-alert");
		alert.hidden = true;
		loading.hidden = false;
		table.hidden = true;
		empty.hidden = true;
		try {
			const result = await api("custom_app.quotation_recreation.get_dashboard_data", {
				filters: formFilters(), page: currentPage, page_size: pageSize,
			});
			totalRows = result.total;
			$("#qad-rows").innerHTML = result.rows.map(rowHtml).join("");
			loading.hidden = true;
			if (!result.rows.length) {
				empty.hidden = false;
			} else {
				table.hidden = false;
			}
			const first = totalRows ? ((currentPage - 1) * pageSize) + 1 : 0;
			const last = Math.min(currentPage * pageSize, totalRows);
			$("#qad-page-info").textContent = __("Showing {0}–{1} of {2}", [first, last, totalRows]);
			$("#qad-prev").disabled = currentPage <= 1;
			$("#qad-next").disabled = currentPage * pageSize >= totalRows;
		} catch (error) {
			loading.hidden = true;
			showError(error);
		}
	}

	function quoteCard(title, quote) {
		if (!quote) return `<section class="qad-detail-card"><h3>${escapeHtml(title)}</h3><p class="qad-email-meta">${__("No replacement quotation has been created yet.")}</p></section>`;
		return `<section class="qad-detail-card"><h3>${escapeHtml(title)} · ${escapeHtml(quote.name)}</h3>
			<div class="qad-detail-pair"><span>${__("Status")}</span><span>${escapeHtml(quote.status)}${quote.custom_metal_price_invalidated ? ` (${__("Invalidated")})` : ""}</span></div>
			<div class="qad-detail-pair"><span>${__("Company")}</span><span>${escapeHtml(quote.company)}</span></div>
			<div class="qad-detail-pair"><span>${__("Transaction Date")}</span><span>${dateText(quote.transaction_date, true)}</span></div>
			<div class="qad-detail-pair"><span>${__("Valid Until")}</span><span>${dateText(quote.valid_till, true)}</span></div>
			<div class="qad-detail-pair"><span>${__("Grand Total")}</span><span>${currency(quote.grand_total, quote.currency)}</span></div></section>`;
	}

	function detailsHtml(data, history) {
		const original = data.original;
		const replacement = data.replacement;
		const request = data.request;
		const response = request.response || {};
		const oldItems = original?.items || [];
		const newItems = replacement?.items || [];
		let comparison = `<div class="qad-table-wrap"><table class="qad-detail-table"><thead><tr><th>${__("Item")}</th><th>${__("Qty / UOM")}</th><th>${__("Old Rate")}</th><th>${__("New Rate")}</th><th>${__("Old Amount")}</th><th>${__("New Amount")}</th></tr></thead><tbody>`;
		for (let index = 0; index < Math.max(oldItems.length, newItems.length); index++) {
			const oldItem = oldItems[index] || {};
			const newItem = newItems[index] || {};
			comparison += `<tr><td>${escapeHtml(newItem.item_code || oldItem.item_code)}<br><span class="qad-email-meta">${escapeHtml(newItem.item_name || oldItem.item_name)}</span></td><td>${escapeHtml(newItem.qty ?? oldItem.qty)} / ${escapeHtml(newItem.uom || oldItem.uom)}</td><td>${currency(oldItem.rate, original.currency)}</td><td>${newItem.rate == null ? "—" : currency(newItem.rate, replacement.currency)}</td><td>${currency(oldItem.amount, original.currency)}</td><td>${newItem.amount == null ? "—" : currency(newItem.amount, replacement.currency)}</td></tr>`;
		}
		comparison += "</tbody></table></div>";
		const emailHtml = history.length ? history.map((entry) => `<article class="qad-email-entry"><div class="qad-email-head"><strong>${escapeHtml(entry.kind)}: ${escapeHtml(entry.subject || "")}</strong><span class="qad-badge">${escapeHtml(entry.status || "")}</span></div>
			<div class="qad-email-meta">${dateText(entry.date)} · ${escapeHtml(entry.sender || "")} ${entry.message_id ? `· Message-ID: ${escapeHtml(entry.message_id)}` : ""} ${entry.quotation ? `· ${escapeHtml(entry.quotation)}` : ""}</div>
			${entry.recipients?.length ? `<div class="qad-email-meta">${__("Recipients")}: ${entry.recipients.map((recipient) => `${escapeHtml(recipient.recipient)} (${escapeHtml(recipient.status || "")})`).join(", ")}</div>` : ""}
			${entry.response ? `<div class="qad-email-meta">${__("Customer response")}: ${escapeHtml(entry.response)}</div>` : ""}
			${entry.body ? `<pre class="qad-email-message">${escapeHtml(entry.body)}</pre>` : ""}${entry.error ? `<pre class="qad-email-message">${escapeHtml(entry.error)}</pre>` : ""}</article>`).join("") : `<p class="qad-email-meta">${__("No email history found for this request.")}</p>`;
		return `<div class="qad-detail-grid">
			<section class="qad-detail-card"><h3>${__("Customer")}</h3><div class="qad-detail-pair"><span>${__("Name")}</span><span>${escapeHtml(data.customer.customer_name)}</span></div><div class="qad-detail-pair"><span>${__("Email")}</span><span>${escapeHtml(data.customer.email)}</span></div><div class="qad-detail-pair"><span>${__("Mobile")}</span><span>${escapeHtml(data.customer.mobile_no || "—")}</span></div><div class="qad-detail-pair"><span>${__("Customer Response")}</span><span>${escapeHtml(response.response_type || "Pending")} · ${dateText(response.response_time || request.customer_response_at)}</span></div></section>
			<section class="qad-detail-card"><h3>${__("Approval Summary")}</h3><div class="qad-detail-pair"><span>${__("Created")}</span><span>${dateText(request.creation)}</span></div><div class="qad-detail-pair"><span>${__("Approval Status")}</span><span>${escapeHtml(request.approval_status || request.request_status)}</span></div><div class="qad-detail-pair"><span>${__("Old Grand Total")}</span><span>${currency(request.old_total, request.currency)}</span></div><div class="qad-detail-pair"><span>${__("New Grand Total")}</span><span>${request.new_total == null ? "—" : currency(request.new_total, request.currency)}</span></div><div class="qad-detail-pair"><span>${__("Price Difference")}</span><span>${request.new_total == null ? "—" : currency(request.price_difference, request.currency)}</span></div><div class="qad-detail-pair"><span>${__("Manager Decision")}</span><span>${escapeHtml(request.approved_by || "—")} · ${dateText(request.approved_at)}</span></div>${request.rejection_reason ? `<div class="qad-detail-pair"><span>${__("Rejection Reason")}</span><span>${escapeHtml(request.rejection_reason)}</span></div>` : ""}</section>
			${quoteCard(__("Original Draft (Invalidated)"), original)}${quoteCard(__("New Quotation"), replacement)}
			<section class="qad-detail-card" style="grid-column:1/-1"><h3>${__("Item-wise Price Comparison")}</h3>${comparison}</section>
			<section class="qad-history" style="grid-column:1/-1"><h3>${__("Customer Email History")}</h3>${emailHtml}</section>
		</div>`;
	}

	async function viewRequest(requestName) {
		const dialog = $("#qad-details-dialog");
		$("#qad-details-content").innerHTML = `<div class="qad-loading">${__("Loading details and email history…")}</div>`;
		dialog.showModal();
		try {
			const [detail, history] = await Promise.all([
				api("custom_app.quotation_recreation.get_quotation_details", { request_name: requestName }),
				api("custom_app.quotation_recreation.get_customer_email_history", { request_name: requestName }),
			]);
			$("#qad-details-title").textContent = `${detail.original.name} · ${detail.replacement?.name || __("Awaiting customer")}`;
			$("#qad-details-content").innerHTML = detailsHtml(detail, history);
		} catch (error) {
			$("#qad-details-content").textContent = error.message || __("Unable to load quotation details.");
		}
	}

	async function approve(requestName) {
		if (!window.confirm(__("Approve and submit this replacement quotation? ERPNext validation and workflow rules will run."))) return;
		try {
			await api("custom_app.quotation_recreation.dashboard_approve_request", { request_name: requestName });
			notify(__("Quotation approved and submitted."));
			await Promise.all([loadSummary(), loadRows()]);
		} catch (error) { showError(error); }
	}

	function openReject(requestName) {
		activeRejectRequest = requestName;
		$("#qad-reject-form [name=reason]").value = "";
		$("#qad-reject-dialog").showModal();
	}

	$("#qad-filters").addEventListener("submit", (event) => { event.preventDefault(); currentPage = 1; loadRows(); });
	$("#qad-refresh").addEventListener("click", () => Promise.all([loadSummary(), loadRows()]));
	$("#qad-prev").addEventListener("click", () => { if (currentPage > 1) { currentPage--; loadRows(); } });
	$("#qad-next").addEventListener("click", () => { if (currentPage * pageSize < totalRows) { currentPage++; loadRows(); } });
	$("#qad-rows").addEventListener("click", (event) => {
		const button = event.target.closest("[data-action]");
		if (!button) return;
		const { action, request } = button.dataset;
		if (action === "view") viewRequest(request);
		if (action === "approve") approve(request);
		if (action === "reject") openReject(request);
	});
	$("#qad-reject-form").addEventListener("submit", async (event) => {
		event.preventDefault();
		const reason = $("#qad-reject-form [name=reason]").value.trim();
		if (!reason || !activeRejectRequest) return;
		const submit = $("#qad-reject-form [type=submit]");
		submit.disabled = true;
		try {
			await api("custom_app.quotation_recreation.dashboard_reject_request", { request_name: activeRejectRequest, reason });
			$("#qad-reject-dialog").close();
			notify(__("Quotation request rejected."));
			await Promise.all([loadSummary(), loadRows()]);
		} catch (error) { showError(error); }
		finally { submit.disabled = false; }
	});
	document.querySelectorAll("[data-close]").forEach((button) => button.addEventListener("click", () => $(`#${button.dataset.close}`).close()));
	document.querySelectorAll("dialog").forEach((dialog) => dialog.addEventListener("click", (event) => {
		if (event.target === dialog) dialog.close();
	}));

	Promise.all([loadCompanies(), loadSummary(), loadRows()]).catch(showError);
})();
