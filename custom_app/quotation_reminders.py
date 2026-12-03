"""Daily reminders for submitted customer quotations approaching expiry."""

import frappe
from frappe import _
from frappe.utils import add_days, fmt_money, getdate, get_url_to_form, nowdate, validate_email_address

logger = frappe.logger("custom_app.quotation_reminders")
PENDING_QUOTATION_STATUSES = ("Open", "Replied")
REMINDER_DAYS_BEFORE_EXPIRY = 2


def set_default_quotation_validity(doc, method=None):
	"""Default new customer quotations to seven days when expiry is not explicit."""
	if doc.quotation_to == "Customer" and not doc.valid_till:
		doc.valid_till = add_days(doc.transaction_date or nowdate(), 7)


def send_due_quotation_reminders():
	"""Send one reminder on the date two days before a submitted quote expires."""
	today = nowdate()
	reminder_date = add_days(today, REMINDER_DAYS_BEFORE_EXPIRY)
	quotation_names = frappe.get_all(
		"Quotation",
		filters={
			"docstatus": 1,
			"status": ["in", PENDING_QUOTATION_STATUSES],
			"valid_till": reminder_date,
			"custom_metal_price_invalidated": 0,
		},
		pluck="name",
		limit_page_length=0,
	)
	failed_reminders = frappe.get_all(
		"Quotation Reminder Log", filters={"email_status": "Failed"}, pluck="quotation", limit_page_length=0
	)
	if failed_reminders:
		quotation_names.extend(
			frappe.get_all(
				"Quotation",
				filters={
					"name": ["in", failed_reminders],
					"docstatus": 1,
					"status": ["in", PENDING_QUOTATION_STATUSES],
					"valid_till": [">=", today],
					"custom_metal_price_invalidated": 0,
				},
				pluck="name",
				limit_page_length=0,
			)
		)

	for name in set(quotation_names):
		try:
			process_quotation_reminder(name)
		except Exception:
			logger.exception("Quotation reminder failed: quotation=%s", name)
			frappe.log_error(frappe.get_traceback(), _("Quotation reminder failed: {0}").format(name))


def process_quotation_reminder(quotation_name):
	quotation = frappe.get_doc("Quotation", quotation_name)
	if not _is_pending_quotation(quotation):
		logger.info("Reminder skipped: quotation=%s status=%s docstatus=%s", quotation.name, quotation.status, quotation.docstatus)
		return
	if frappe.db.exists(
		"Sales Order Item", {"prevdoc_docname": quotation.name, "docstatus": 1}
	):
		logger.info("Reminder skipped: quotation=%s already has a submitted Sales Order", quotation.name)
		return

	log_name = frappe.db.get_value("Quotation Reminder Log", {"quotation": quotation.name}, "name")
	if log_name:
		log = frappe.get_doc("Quotation Reminder Log", log_name)
		if _reminder_email_already_created(log) or getdate(quotation.valid_till) < getdate(nowdate()):
			return
	else:
		log = frappe.get_doc({
			"doctype": "Quotation Reminder Log",
			"quotation": quotation.name,
			"customer": quotation.party_name,
			"reminder_date": nowdate(),
			"expiry_date": quotation.valid_till,
			"quoted_amount": quotation.grand_total,
			"currency": quotation.currency,
			"email_status": "Not Sent",
		})
		log.insert(ignore_permissions=True)

	log.desk_notifications_created = _create_system_manager_notifications(quotation)
	log.save(ignore_permissions=True)
	_send_customer_reminder(quotation, log)


def _reminder_email_already_created(log):
	return log.email_status in ("Queued", "Sent")


def _is_pending_quotation(quotation):
	return bool(
		quotation.quotation_to == "Customer"
		and quotation.docstatus == 1
		and quotation.status in PENDING_QUOTATION_STATUSES
		and quotation.valid_till
		and getdate(quotation.valid_till) >= getdate(nowdate())
		and not quotation.get("custom_metal_price_invalidated")
	)


def _send_customer_reminder(quotation, log):
	customer_email = (
		frappe.db.get_value("Customer", quotation.party_name, "email_id") or quotation.contact_email
	)
	log.customer_email = customer_email
	if not customer_email or not validate_email_address(customer_email, throw=False):
		log.email_status = "Failed"
		log.error_message = _("Customer has no valid email address.")
		log.save(ignore_permissions=True)
		logger.error("Quotation reminder has no valid customer email: quotation=%s customer=%s", quotation.name, quotation.party_name)
		return

	company_name = frappe.db.get_value("Company", quotation.company, "company_name") or quotation.company
	customer_name = frappe.utils.escape_html(quotation.customer_name or quotation.party_name)
	subject = _("Reminder: Your Quotation is Pending – {0}").format(quotation.name)
	message = _(
		"Dear {customer_name},<br><br>This is a reminder that your quotation {quotation_id} is still pending.<br><br>"
		"Quotation date: {quotation_date}<br>Valid until: {expiry_date}<br>Quoted amount: {amount}<br>Status: {status}<br><br>"
		"Please review and confirm your quotation before it expires.<br><br>Thank you.<br><br>{company_name}"
	).format(
		customer_name=customer_name,
		quotation_id=frappe.utils.escape_html(quotation.name),
		quotation_date=frappe.utils.formatdate(quotation.transaction_date),
		expiry_date=frappe.utils.formatdate(quotation.valid_till),
		amount=fmt_money(quotation.grand_total, currency=quotation.currency),
		status=frappe.utils.escape_html(quotation.status),
		company_name=frappe.utils.escape_html(company_name),
	)
	try:
		queue = frappe.sendmail(
			recipients=[customer_email],
			subject=subject,
			message=message,
			reference_doctype="Quotation",
			reference_name=quotation.name,
			delayed=True,
		)
		if not queue or not queue.name or not frappe.db.exists("Email Queue", queue.name):
			frappe.throw(_("Frappe did not persist an Email Queue record for this quotation reminder."))
		log.email_queue = queue.name
		log.email_status = "Queued"
		log.error_message = None
		log.save(ignore_permissions=True)
		logger.info("Quotation reminder queued: quotation=%s email_queue=%s", quotation.name, queue.name)
	except Exception:
		log.email_status = "Failed"
		log.error_message = frappe.get_traceback()
		log.save(ignore_permissions=True)
		logger.exception("Quotation reminder email failed: quotation=%s recipient=%s", quotation.name, customer_email)
		frappe.log_error(log.error_message, _("Quotation reminder email failed"))


def _create_system_manager_notifications(quotation):
	from frappe.utils.user import get_system_managers

	remaining_days = max((frappe.utils.getdate(quotation.valid_till) - frappe.utils.getdate(nowdate())).days, 0)
	title = _("Quotation {0} is pending").format(quotation.name)
	customer_name = quotation.customer_name or quotation.party_name
	description = _(
		"Quotation {quotation} for {customer} ({amount}), created on {created}, is still pending. "
		"It expires on {expiry} with {days} days remaining. Current status: {status}."
	).format(
		quotation=quotation.name,
		customer=customer_name,
		amount=fmt_money(quotation.grand_total, currency=quotation.currency),
		created=frappe.utils.formatdate(quotation.transaction_date),
		expiry=frappe.utils.formatdate(quotation.valid_till),
		days=remaining_days,
		status=quotation.status,
	)
	created_count = 0
	for user in get_system_managers(only_name=True):
		filters = {"for_user": user, "document_type": "Quotation", "document_name": quotation.name, "title": title}
		if frappe.db.exists("Notification Log", filters):
			continue
		frappe.get_doc({
			"doctype": "Notification Log",
			"type": "Alert",
			"for_user": user,
			"from_user": "Administrator",
			"title": title,
			"description": description,
			"document_type": "Quotation",
			"document_name": quotation.name,
			"link": get_url_to_form("Quotation", quotation.name),
			"read": 0,
		}).insert(ignore_permissions=True)
		created_count += 1
	return created_count
