"""Invoice payment snapshots, printable statements, and customer email delivery."""

import hashlib
import json

import frappe
from frappe import _
from frappe.utils import cint, flt, fmt_money, now_datetime, validate_email_address

logger = frappe.logger("custom_app.payment_tracking")
PAYMENT_STATEMENT_PRINT_FORMAT = "Customer Payment Statement"


def ensure_payment_statement_print_format():
	"""Install/update the managed Sales Invoice payment statement format."""
	from pathlib import Path

	html = Path(__file__).with_name("templates").joinpath("payment_statement.html").read_text()
	values = {
		"doctype": "Print Format",
		"name": PAYMENT_STATEMENT_PRINT_FORMAT,
		"doc_type": "Sales Invoice",
		"module": "papl",
		"custom_format": 1,
		"print_format_type": "Jinja",
		"standard": "No",
		"disabled": 0,
		"html": html,
		"raw_printing": 0,
	}
	if frappe.db.exists("Print Format", PAYMENT_STATEMENT_PRINT_FORMAT):
		doc = frappe.get_doc("Print Format", PAYMENT_STATEMENT_PRINT_FORMAT)
		doc.update(values)
		doc.save(ignore_permissions=True)
	else:
		frappe.get_doc(values).insert(ignore_permissions=True)


def on_sales_invoice_submit(doc, method=None):
	"""Handle invoice-side advances/POS payments created during invoice submission."""
	invoice_names = set()
	if doc.docstatus == 1 and flt(doc.paid_amount) > 0 and not doc.is_return:
		invoice_names.add(doc.name)
	if doc.is_return and doc.return_against:
		invoice_names.add(doc.return_against)
	if doc.get_doc_before_save() and doc.is_return and doc.return_against:
		invoice_names.add(doc.return_against)
	if invoice_names:
		_enqueue_invoice_statements(invoice_names, doc.name, suppress_email=(doc.docstatus == 2))


def on_payment_voucher_change(doc, method=None):
	"""Watch submitted/cancelled and reconciled Payment Entry and Journal Entry events."""
	invoice_names = _get_voucher_invoice_references(doc)
	if invoice_names:
		_enqueue_invoice_statements(invoice_names, doc.name, suppress_email=(method == "on_cancel"))


def on_unreconcile_payment_submit(doc, method=None):
	invoice_names = {
		row.reference_name
		for row in doc.get("allocations", [])
		if row.reference_doctype == "Sales Invoice" and row.reference_name
	}
	if invoice_names:
		_enqueue_invoice_statements(sorted(invoice_names), doc.name, suppress_email=True)


def _get_voucher_invoice_references(doc):
	invoice_names = set()
	previous = doc.get_doc_before_save()
	for source in (doc, previous):
		if not source:
			continue
		if doc.doctype == "Payment Entry":
			rows = source.get("references", [])
			for row in rows:
				if row.reference_doctype == "Sales Invoice" and row.reference_name:
					invoice_names.add(row.reference_name)
		elif doc.doctype == "Journal Entry":
			rows = source.get("accounts", [])
			for row in rows:
				if row.reference_type == "Sales Invoice" and row.reference_name:
					invoice_names.add(row.reference_name)
	return invoice_names


def _enqueue_invoice_statements(invoice_names, source_name, suppress_email=False):
	for invoice_name in sorted(set(invoice_names)):
		if not frappe.db.exists("Sales Invoice", invoice_name):
			logger.warning("Payment statement skipped; invoice no longer exists: invoice=%s source=%s", invoice_name, source_name)
			continue
		frappe.enqueue(
			"custom_app.payment_tracking.process_invoice_payment_statement",
			queue="long",
			invoice_name=invoice_name,
			source_name=source_name,
			suppress_email=suppress_email,
			enqueue_after_commit=True,
		)


def get_invoice_payment_snapshot(invoice):
	"""Read effective invoice totals and current ledger allocations for a stable event key."""
	rows = frappe.get_all(
		"Payment Ledger Entry",
		filters={
			"against_voucher_type": "Sales Invoice",
			"against_voucher_no": invoice.name,
			"party_type": "Customer",
			"party": invoice.customer,
			"company": invoice.company,
			"delinked": 0,
			"amount": ["<", 0],
		},
		fields=[
			"posting_date", "voucher_type", "voucher_no", "voucher_detail_no",
			"amount", "account_currency", "amount_in_account_currency",
		],
		order_by="posting_date asc, voucher_type asc, voucher_no asc, voucher_detail_no asc",
		limit_page_length=0,
	)
	ledger = [
		{
			"posting_date": str(row.get("posting_date") or ""),
			"voucher_type": row.get("voucher_type"),
			"voucher_no": row.get("voucher_no"),
			"voucher_detail_no": row.get("voucher_detail_no"),
			"amount": flt(row.get("amount")),
			"currency": row.get("account_currency"),
			"amount_in_account_currency": flt(row.get("amount_in_account_currency")),
		}
		for row in rows
	]
	outstanding = flt(invoice.outstanding_amount, invoice.precision("outstanding_amount"))
	# ERPNext's paid_amount is not consistently populated for allocated Payment
	# Entries on Sales Invoice. The outstanding balance is maintained in invoice
	# currency by the receivable ledger and correctly reverses on cancellation.
	paid = max(flt(invoice.grand_total) - outstanding, 0)
	if outstanding <= 0 and paid >= flt(invoice.grand_total):
		payment_status = "Paid"
	elif paid > 0:
		payment_status = "Partially Paid"
	else:
		payment_status = "Unpaid"
	state = {
		"invoice": invoice.name,
		"grand_total": flt(invoice.grand_total),
		"paid_amount": paid,
		"outstanding_amount": outstanding,
		"status": payment_status,
		"payment_status": payment_status,
		"ledger": ledger,
	}
	serialized = json.dumps(state, sort_keys=True, separators=(",", ":"), default=str)
	return state, hashlib.sha256(serialized.encode()).hexdigest()


def get_payment_event_key(snapshot_key, source_name):
	"""Distinguish later reversals returning to an earlier balance state."""
	return hashlib.sha256(f"{snapshot_key}:{source_name or ''}".encode()).hexdigest()


def process_invoice_payment_statement(invoice_name, source_name=None, suppress_email=False):
	"""Create one queue-backed statement email for each distinct invoice payment state."""
	invoice = frappe.get_doc("Sales Invoice", invoice_name, for_update=True)
	if invoice.docstatus != 1 or invoice.is_return or invoice.is_internal_customer:
		logger.info("Payment statement skipped: invoice=%s docstatus=%s return=%s", invoice.name, invoice.docstatus, invoice.is_return)
		return
	state, snapshot_key = get_invoice_payment_snapshot(invoice)
	if not should_send_payment_email(state["payment_status"], suppress_email=suppress_email):
		logger.info("Payment email skipped: invoice=%s source=%s status=%s suppressed=%s", invoice.name, source_name, state["payment_status"], suppress_email)
		return
	event_key = get_payment_event_key(snapshot_key, source_name)
	prior_full_payment = frappe.db.exists(
		"Invoice Payment Statement Log", {"sales_invoice": invoice.name, "full_payment": 1, "email_status": ["in", ["Queued", "Sent"]]}
	)
	if not should_send_payment_email(state["payment_status"], prior_full_payment=bool(prior_full_payment)):
		logger.info("Final payment email already sent: invoice=%s source=%s", invoice.name, source_name)
		return
	log_name = frappe.db.get_value("Invoice Payment Statement Log", {"event_key": event_key}, "name")
	if log_name:
		log = frappe.get_doc("Invoice Payment Statement Log", log_name)
		if log.email_status != "Failed":
			logger.info("Payment statement deduplicated: invoice=%s event=%s", invoice.name, event_key)
			return
	else:
		log = None

	is_full_payment = state["payment_status"] == "Paid" and not prior_full_payment
	if not log:
		log = frappe.get_doc({
			"doctype": "Invoice Payment Statement Log",
			"sales_invoice": invoice.name,
			"event_key": event_key,
			"source_document": source_name,
			"event_snapshot": json.dumps(state, sort_keys=True, default=str),
			"invoice_amount": invoice.grand_total,
			"received_amount": state["paid_amount"],
			"outstanding_amount": invoice.outstanding_amount,
			"currency": invoice.currency,
			"payment_status": state["payment_status"],
			"full_payment": cint(is_full_payment),
			"email_status": "Processing",
		})
		try:
			log.insert(ignore_permissions=True)
		except (frappe.DuplicateEntryError, frappe.UniqueValidationError):
			logger.info("Concurrent payment statement deduplicated: invoice=%s event=%s", invoice.name, event_key)
			return
	else:
		log.email_status = "Processing"
		log.error_message = None
		log.save(ignore_permissions=True)

	customer_email = frappe.db.get_value("Customer", invoice.customer, "email_id") or invoice.contact_email
	log.customer_email = customer_email
	if not customer_email or not validate_email_address(customer_email, throw=False):
		_fail_log(log, _("Customer has no valid email address."))
		return

	company_name = frappe.db.get_value("Company", invoice.company, "company_name") or invoice.company
	subject, message, attachments = _build_payment_email(invoice, state, is_full_payment, company_name)
	try:
		queue = frappe.sendmail(
			recipients=[customer_email],
			subject=subject,
			message=message,
			reference_doctype="Sales Invoice",
			reference_name=invoice.name,
			attachments=attachments,
			delayed=True,
		)
		if not queue or not queue.name or not frappe.db.exists("Email Queue", queue.name):
			frappe.throw(_("Frappe did not persist an Email Queue record for invoice {0}.").format(invoice.name))
		log.email_queue = queue.name
		log.email_status = "Queued"
		log.error_message = None
		log.save(ignore_permissions=True)
		logger.info("Invoice statement queued: invoice=%s email_queue=%s status=%s source=%s", invoice.name, queue.name, state["payment_status"], source_name)
	except Exception:
		_fail_log(log, frappe.get_traceback())
		frappe.log_error(log.error_message, _("Invoice payment statement email failed: {0}").format(invoice.name))


def _build_payment_email(invoice, state, is_full_payment, company_name):
	"""Build partial text notice or final paid notice with the official invoice PDF."""
	if is_full_payment:
		subject = _("Payment Completed – Invoice {0}").format(invoice.name)
		intro = _("Thank you for your payment! This invoice has been fully settled.")
	else:
		subject = _("Partial Payment Received – Invoice {0}").format(invoice.name)
		intro = _("We have recorded a partial payment against this invoice.")
	message = _(
		"Dear {customer},<br><br>{intro}<br><br>Invoice Amount: {invoice_amount}<br>"
		"Total Amount Received: {received_amount}<br>Remaining Balance: {outstanding_amount}<br>"
		"Payment Status: {payment_status}<br><br>{attachment_note}<br><br>Regards,<br>{company}"
	).format(
		customer=frappe.utils.escape_html(invoice.customer_name or invoice.customer),
		intro=intro,
		invoice_amount=fmt_money(invoice.grand_total, currency=invoice.currency),
		received_amount=fmt_money(state["paid_amount"], currency=invoice.currency),
		outstanding_amount=fmt_money(invoice.outstanding_amount, currency=invoice.currency),
		payment_status=state["payment_status"],
		attachment_note=(
			_("Please find the official Sales Invoice PDF attached.") if is_full_payment
			else _("This partial payment update is provided for your records; no invoice PDF is attached.")
		),
		company=frappe.utils.escape_html(company_name),
	)
	attachments = [{"print_format_attachment": 1, "doctype": "Sales Invoice", "name": invoice.name}] if is_full_payment else []
	return subject, message, attachments


def should_send_payment_email(payment_status, suppress_email=False, prior_full_payment=False):
	"""Only notify for active partial payments or the first full settlement."""
	if suppress_email or payment_status == "Unpaid":
		return False
	return not (payment_status == "Paid" and prior_full_payment)


def _fail_log(log, message):
	log.email_status = "Failed"
	log.error_message = message
	log.save(ignore_permissions=True)
	logger.error("Invoice statement failed: invoice=%s reason=%s", log.sales_invoice, message)


def sync_email_delivery_statuses():
	"""Reflect terminal Email Queue states in this app's audit logs."""
	for doctype in (
		"Metal Price Change Notification",
		"Quotation Reminder Log",
		"Invoice Payment Statement Log",
	):
		for row in frappe.get_all(
			doctype,
			filters={"email_status": ["in", ["Queued", "Failed"]], "email_queue": ["is", "set"]},
			fields=["name", "email_queue", "email_status", "error_message"],
			limit_page_length=0,
		):
			queue = frappe.db.get_value("Email Queue", row.email_queue, ["status", "error"], as_dict=True)
			if not queue:
				continue
			if queue.status == "Sent":
				frappe.db.set_value(doctype, row.name, {"email_status": "Sent", "error_message": None})
			elif queue.status == "Error":
				frappe.db.set_value(
					doctype,
					row.name,
					{"email_status": "Failed", "error_message": queue.error or _("Email Queue reached Error status.")},
				)
			elif queue.error:
				frappe.db.set_value(doctype, row.name, "error_message", queue.error)
