"""Customer controlled recreation and manager approval for invalidated quotes."""

import hashlib
import re
import secrets
from datetime import timedelta
from email.utils import parseaddr

import frappe
from frappe import _
from frappe.utils import add_days, get_url, now_datetime, nowdate, validate_email_address

logger = frappe.logger("custom_app.quotation_recreation")
TOKEN_TTL_DAYS = 14
MANAGER_ROLES = {"System Manager", "Sales Manager"}


def install_custom_fields():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	create_custom_fields({"Quotation": [{
		"fieldname": "custom_recreated_from_quotation",
		"label": _("Recreated From Quotation"),
		"fieldtype": "Link",
		"options": "Quotation",
		"insert_after": "custom_metal_price_invalidated",
		"read_only": 1,
		"no_copy": 1,
	}]}, update=True)


def _token_hash(token):
	return hashlib.sha256(token.encode("utf-8")).hexdigest()


def get_or_create_recreation_request(notification, quotation):
	"""Return an existing request or create one; only the email gets the raw token."""
	request_name = frappe.db.get_value(
		"Customer Quotation Recreation Request", {"metal_notification": notification.name}, "name"
	)
	if request_name:
		request = frappe.get_doc("Customer Quotation Recreation Request", request_name)
		# A failed original send may be retried; issue a fresh token only if it expired.
		if request.token_expires_at and request.token_expires_at > now_datetime():
			return request, None
		token = secrets.token_urlsafe(32)
		request.token_hash = _token_hash(token)
		request.token_expires_at = now_datetime() + timedelta(days=TOKEN_TTL_DAYS)
		request.save(ignore_permissions=True)
		return request, token

	customer_email = frappe.db.get_value("Customer", quotation.party_name, "email_id") or quotation.contact_email
	if not customer_email or not validate_email_address(customer_email, throw=False):
		frappe.throw(_("Cannot create a recreation request without a valid customer email."))
	token = secrets.token_urlsafe(32)
	request = frappe.get_doc({
		"doctype": "Customer Quotation Recreation Request",
		"metal_notification": notification.name,
		"original_quotation": quotation.name,
		"customer": quotation.party_name,
		"customer_email": customer_email,
		"currency": quotation.currency,
		"token_hash": _token_hash(token),
		"token_expires_at": now_datetime() + timedelta(days=TOKEN_TTL_DAYS),
		"request_status": "Awaiting Customer",
		"approval_status": "Not Requested",
		"old_total": quotation.grand_total,
	}).insert(ignore_permissions=True)
	logger.info("Recreation request created: request=%s quotation=%s notification=%s", request.name, quotation.name, notification.name)
	return request, token


def get_response_links(request, raw_token=None):
	# A resend needs a fresh visible token; do not expose or attempt to reverse its stored hash.
	if not raw_token:
		raw_token = secrets.token_urlsafe(32)
		request.token_hash = _token_hash(raw_token)
		request.token_expires_at = now_datetime() + timedelta(days=TOKEN_TTL_DAYS)
		request.save(ignore_permissions=True)
	base = get_url("/api/method/custom_app.quotation_recreation.customer_response")
	marker = f"[[QREPLY:{raw_token}]]"
	return {
		"yes": f"{base}?token={raw_token}&choice=YES",
		"no": f"{base}?token={raw_token}&choice=NO",
		"reply_yes": f"mailto:{request.customer_email}?subject={marker}%20YES&body=YES",
		"reply_no": f"mailto:{request.customer_email}?subject={marker}%20NO&body=NO",
	}


def _request_for_token(token, lock=False):
	if not token:
		frappe.throw(_("This response link is invalid."), frappe.PermissionError)
	name = frappe.db.get_value("Customer Quotation Recreation Request", {"token_hash": _token_hash(token)}, "name")
	if not name:
		frappe.throw(_("This response link is invalid or has already been used."), frappe.PermissionError)
	request = frappe.get_doc("Customer Quotation Recreation Request", name, for_update=lock)
	if request.token_expires_at < now_datetime():
		frappe.throw(_("This response link has expired."))
	if request.request_status != "Awaiting Customer":
		frappe.throw(_("A response has already been recorded for this request."))
	return request


@frappe.whitelist(allow_guest=True)
def customer_response(token, choice):
	"""Consume a secure one-use YES/NO link and show the recorded outcome."""
	choice = (choice or "").strip().upper()
	if choice not in {"YES", "NO"}:
		frappe.throw(_("Response must be YES or NO."))
	request = _request_for_token(token, lock=True)
	if choice == "NO":
		_record_customer_response(request, "No", source="Secure Link")
		request.request_status = "Declined"
		request.customer_response_at = now_datetime()
		request.save(ignore_permissions=True)
		request.token_hash = None
		request.save(ignore_permissions=True)
		return frappe.respond_as_web_page(_("Response recorded"), _("Thank you. We have recorded that you do not need a new quotation."))

	try:
		new_quote = _create_replacement_quotation(request)
	except Exception as exc:
		request.request_status = "Rate Unavailable"
		request.error_message = frappe.get_traceback()
		request.customer_response_at = now_datetime()
		request.save(ignore_permissions=True)
		frappe.log_error(request.error_message, _("Quotation recreation failed: {0}").format(request.name))
		request.token_hash = None
		request.save(ignore_permissions=True)
		_notify_managers(request, _("Current prices unavailable for quotation recreation"))
		_record_customer_response(request, "Yes", source="Secure Link", status="Failed", error=str(exc))
		return frappe.respond_as_web_page(_("Quotation not created"), _("We could not create a quotation because current valid prices are unavailable. Our sales team has been notified."))

	request.replacement_quotation = new_quote.name
	request.new_total = new_quote.grand_total
	request.request_status = "Awaiting Approval"
	request.approval_status = "Pending"
	request.customer_response_at = now_datetime()
	request.save(ignore_permissions=True)
	_record_customer_response(request, "Yes", source="Secure Link")
	request.token_hash = None
	request.save(ignore_permissions=True)
	_notify_managers(request, _("Customer requested a replacement quotation"))
	return frappe.respond_as_web_page(_("Request received"), _("Your new quotation request has been received and is awaiting manager approval."))


def _create_replacement_quotation(request):
	original = frappe.get_doc("Quotation", request.original_quotation)
	if not original.get("custom_metal_price_invalidated"):
		frappe.throw(_("The original quotation is not marked invalid."))
	quote = frappe.copy_doc(original)
	quote.name = None
	quote.docstatus = 0
	quote.status = "Draft"
	quote.custom_metal_price_invalidated = 0
	quote.custom_recreated_from_quotation = original.name
	quote.transaction_date = nowdate()
	quote.valid_till = add_days(nowdate(), 7)
	quote.set_missing_values()
	# ERPNext's item detail resolver applies current party/UOM/date Item Prices and
	# pricing rules to the copied rows. Missing prices must stop creation safely.
	for row in quote.items:
		row.price_list_rate = None
		row.rate = None
		row.net_rate = None
	quote.set_price_list_and_item_details(for_validate=True)
	for row in quote.items:
		if not row.get("price_list_rate") or row.get("price_list_rate") <= 0:
			frappe.throw(_("No current valid price is available for item {0}.").format(row.item_code))
	quote.calculate_taxes_and_totals()
	quote.insert(ignore_permissions=True)
	logger.info("Replacement quotation created: request=%s original=%s replacement=%s", request.name, original.name, quote.name)
	return quote


def _record_customer_response(request, response, source, message_id=None, subject=None, body=None, status="Recorded", error=None):
	if message_id and frappe.db.exists("Customer Quotation Response", {"email_message_id": message_id}):
		return
	frappe.get_doc({
		"doctype": "Customer Quotation Response",
		"recreation_request": request.name,
		"original_quotation": request.original_quotation,
		"replacement_quotation": request.replacement_quotation,
		"customer": request.customer,
		"customer_email": request.customer_email,
		"response_type": response,
		"response_time": now_datetime(),
		"source": source,
		"email_message_id": message_id,
		"email_subject": subject,
		"email_body": body,
		"processing_status": status,
		"error_message": error,
	}).insert(ignore_permissions=True)


def on_communication_received(doc, method=None):
	"""Accept only exact YES/NO replies from the request's customer and unique Message-ID."""
	from custom_app.email_classification import enqueue_incoming_communication

	enqueue_incoming_communication(doc, method)
	if doc.sent_or_received != "Received" or doc.communication_medium != "Email":
		return
	if not doc.message_id or not doc.sender:
		return
	match = re.search(r"\[\[QREPLY:([A-Za-z0-9_-]+)\]\]", doc.subject or "")
	if not match or frappe.db.exists("Customer Quotation Response", {"email_message_id": doc.message_id}):
		return
	request = None
	try:
		request = _request_for_token(match.group(1), lock=True)
		sender = parseaddr(doc.sender)[1] or doc.sender
		if sender.strip().lower() != request.customer_email.strip().lower():
			logger.warning("Incoming recreation reply sender mismatch: request=%s sender=%s", request.name, doc.sender)
			return
		choice = (frappe.utils.strip_html(doc.content or "").strip().upper())
		if choice not in {"YES", "NO"}:
			_record_customer_response(request, "Other", source="Authenticated Incoming Email", message_id=doc.message_id,
				subject=doc.subject, body=doc.content, status="Ignored", error=_("Reply body must contain exactly YES or NO."))
			return
		if choice == "NO":
			request.request_status = "Declined"
		else:
			quote = _create_replacement_quotation(request)
			request.replacement_quotation = quote.name
			request.new_total = quote.grand_total
			request.request_status = "Awaiting Approval"
			request.approval_status = "Pending"
			_notify_managers(request, _("Customer requested a replacement quotation"))
		request.customer_response_at = now_datetime()
		request.save(ignore_permissions=True)
		_record_customer_response(request, choice.title(), source="Authenticated Incoming Email", message_id=doc.message_id,
			subject=doc.subject, body=doc.content, status="Recorded")
		request.token_hash = None
		request.save(ignore_permissions=True)
	except Exception:
		logger.exception("Incoming quotation recreation response failed: communication=%s", doc.name)
		error = frappe.get_traceback()
		if request and not frappe.db.exists("Customer Quotation Response", {"email_message_id": doc.message_id}):
			body_choice = frappe.utils.strip_html(doc.content or "").strip().upper()
			response = body_choice.title() if body_choice in {"YES", "NO"} else "Other"
			_record_customer_response(request, response, source="Authenticated Incoming Email", message_id=doc.message_id,
				subject=doc.subject, body=doc.content, status="Failed", error=error)
		frappe.log_error(error, _("Incoming quotation recreation response failed"))


def _assert_manager():
	if not set(frappe.get_roles()).intersection(MANAGER_ROLES):
		frappe.throw(_("You are not authorized to approve quotation recreation requests."), frappe.PermissionError)


def _notify_managers(request, title):
	users = frappe.get_all("Has Role", filters={"role": ["in", sorted(MANAGER_ROLES)]}, pluck="parent", distinct=True)
	for user in users:
		if user == "Guest" or not frappe.db.get_value("User", user, "enabled"):
			continue
		frappe.get_doc({
			"doctype": "Notification Log",
			"for_user": user,
			"from_user": "Administrator",
			"type": "Alert",
			"document_type": "Customer Quotation Recreation Request",
			"document_name": request.name,
			"link": f"/app/quotation-recreation-approval",
			"title": title,
			"description": _("Customer {0}; original quotation {1}. Open the approval portal for details.").format(
				request.customer, request.original_quotation
			),
		}).insert(ignore_permissions=True)


@frappe.whitelist()
def get_pending_approvals():
	_assert_manager()
	requests = frappe.get_all("Customer Quotation Recreation Request",
		filters={"approval_status": ["in", ["Pending", "Approved", "Rejected"]]},
		fields=["name", "creation", "original_quotation", "replacement_quotation", "customer", "customer_email", "currency", "old_total", "new_total", "customer_response_at", "approval_status", "rejection_reason"],
		order_by="creation desc", limit_page_length=100)
	for request in requests:
		original = frappe.get_doc("Quotation", request.original_quotation)
		replacement = frappe.get_doc("Quotation", request.replacement_quotation)
		request.response = "Yes"
		request.total_difference = (request.new_total or 0) - (request.old_total or 0)
		request.items = []
		for idx, old_item in enumerate(original.items):
			new_item = replacement.items[idx] if idx < len(replacement.items) else None
			request.items.append({
				"item_code": old_item.item_code,
				"item_name": old_item.item_name,
				"qty": old_item.qty,
				"old_rate": old_item.rate,
				"new_rate": new_item.rate if new_item else 0,
			})
	return requests


@frappe.whitelist()
def approve_request(request_name):
	_assert_manager()
	request = frappe.get_doc("Customer Quotation Recreation Request", request_name, for_update=True)
	if request.request_status != "Awaiting Approval" or not request.replacement_quotation:
		frappe.throw(_("This request is not awaiting approval."))
	quote = frappe.get_doc("Quotation", request.replacement_quotation)
	if quote.docstatus != 0 or quote.get("custom_metal_price_invalidated"):
		frappe.throw(_("The replacement quotation is no longer an approvable Draft."))
	if not frappe.has_permission("Quotation", "submit", doc=quote):
		frappe.throw(_("You do not have permission to submit this quotation."), frappe.PermissionError)
	quote.submit()
	request.request_status = "Approved"
	request.approval_status = "Approved"
	request.approved_by = frappe.session.user
	request.approved_at = now_datetime()
	request.save(ignore_permissions=True)
	return {"status": "Approved", "quotation": quote.name}


@frappe.whitelist()
def reject_request(request_name, reason):
	_assert_manager()
	if not (reason or "").strip():
		frappe.throw(_("A rejection reason is required."))
	request = frappe.get_doc("Customer Quotation Recreation Request", request_name, for_update=True)
	if request.request_status != "Awaiting Approval":
		frappe.throw(_("This request is not awaiting approval."))
	request.request_status = "Rejected"
	request.approval_status = "Rejected"
	request.rejection_reason = reason.strip()
	request.approved_by = frappe.session.user
	request.approved_at = now_datetime()
	request.save(ignore_permissions=True)
	return {"status": "Rejected"}


def _dashboard_filters(filters=None):
	if isinstance(filters, str):
		filters = frappe.parse_json(filters)
	filters = filters or {}
	allowed_statuses = {"Pending", "Approved", "Rejected", "Awaiting Customer", "Not Requested"}
	status = (filters.get("approval_status") or "").strip()
	response = (filters.get("customer_response") or "").strip()
	if status and status not in allowed_statuses:
		frappe.throw(_("Invalid approval status filter."))
	if response and response not in {"Yes", "No", "Pending"}:
		frappe.throw(_("Invalid customer response filter."))
	date_from = frappe.utils.getdate(filters.get("date_from")) if filters.get("date_from") else None
	date_to = frappe.utils.getdate(filters.get("date_to")) if filters.get("date_to") else None
	if date_from and date_to and date_from > date_to:
		frappe.throw(_("Start date must be before end date."))
	return {
		"search": (filters.get("search") or "").strip()[:140],
		"approval_status": status,
		"customer_response": response,
		"date_from": date_from,
		"date_to": date_to,
		"company": (filters.get("company") or "").strip(),
	}


def _dashboard_where(filters):
	conditions = []
	values = []
	if filters["search"]:
		pattern = f"%{filters['search']}%"
		conditions.append("(r.replacement_quotation LIKE %s OR r.original_quotation LIKE %s OR r.customer LIKE %s OR c.customer_name LIKE %s)")
		values.extend([pattern, pattern, pattern, pattern])
	if filters["date_from"]:
		conditions.append("DATE(r.creation) >= %s")
		values.append(filters["date_from"])
	if filters["date_to"]:
		conditions.append("DATE(r.creation) <= %s")
		values.append(filters["date_to"])
	if filters["company"]:
		conditions.append("q.company = %s")
		values.append(filters["company"])
	if filters["approval_status"]:
		if filters["approval_status"] == "Awaiting Customer":
			conditions.append("r.request_status = %s")
			values.append("Awaiting Customer")
		else:
			conditions.append("r.approval_status = %s")
			values.append(filters["approval_status"])
	if filters["customer_response"]:
		latest_response = "(SELECT cr.response_type FROM `tabCustomer Quotation Response` cr WHERE cr.recreation_request = r.name ORDER BY cr.response_time DESC LIMIT 1)"
		conditions.append(f"COALESCE({latest_response}, 'Pending') = %s")
		values.append(filters["customer_response"])
	return (" AND ".join(conditions) if conditions else "1=1"), values


@frappe.whitelist()
def get_dashboard_summary():
	_assert_dashboard_access()
	return frappe.db.sql("""
		SELECT COUNT(*) AS total_quotations,
			SUM(approval_status = 'Pending') AS pending_approvals,
			SUM(approval_status = 'Approved') AS approved_quotations,
			SUM(approval_status = 'Rejected') AS rejected_quotations,
			SUM(request_status = 'Awaiting Customer') AS awaiting_customer_response
		FROM `tabCustomer Quotation Recreation Request`
	""", as_dict=True)[0]


@frappe.whitelist()
def get_dashboard_companies():
	_assert_dashboard_access()
	return frappe.db.sql("""
		SELECT DISTINCT q.company, co.company_name
		FROM `tabCustomer Quotation Recreation Request` r
		INNER JOIN `tabQuotation` q ON q.name = r.original_quotation
		LEFT JOIN `tabCompany` co ON co.name = q.company
		WHERE q.company IS NOT NULL AND q.company != ''
		ORDER BY co.company_name, q.company
	""", as_dict=True)


@frappe.whitelist()
def get_dashboard_data(filters=None, page=1, page_size=20):
	_assert_dashboard_access()
	filters = _dashboard_filters(filters)
	page = max(frappe.utils.cint(page), 1)
	page_size = min(max(frappe.utils.cint(page_size) or 20, 1), 100)
	where, values = _dashboard_where(filters)
	from_sql = """
		FROM `tabCustomer Quotation Recreation Request` r
		LEFT JOIN `tabCustomer` c ON c.name = r.customer
		LEFT JOIN `tabQuotation` q ON q.name = r.original_quotation
	"""
	total = frappe.db.sql(f"SELECT COUNT(*) {from_sql} WHERE {where}", values)[0][0]
	latest_response = "(SELECT cr.response_type FROM `tabCustomer Quotation Response` cr WHERE cr.recreation_request = r.name ORDER BY cr.response_time DESC LIMIT 1)"
	rows = frappe.db.sql(f"""
		SELECT r.name AS request_name, r.replacement_quotation, r.original_quotation,
			r.customer, COALESCE(c.customer_name, r.customer) AS customer_name,
			r.customer_email, r.currency, r.old_total, r.new_total,
			r.approval_status, r.request_status, r.customer_response_at, r.creation,
			r.rejection_reason, q.company,
			COALESCE({latest_response}, 'Pending') AS customer_response
		{from_sql}
		WHERE {where}
		ORDER BY r.creation DESC
		LIMIT %s OFFSET %s
	""", values + [page_size, (page - 1) * page_size], as_dict=True)
	for row in rows:
		row.price_difference = (row.new_total or 0) - (row.old_total or 0)
	return {"rows": rows, "total": total, "page": page, "page_size": page_size}


def _get_manager_request(request_name):
	_assert_dashboard_access()
	return frappe.get_doc("Customer Quotation Recreation Request", request_name)


def _assert_dashboard_access(write=False):
	_assert_manager()
	permission = "write" if write else "read"
	if not frappe.has_permission("Customer Quotation Recreation Request", permission):
		frappe.throw(_("You do not have permission to access quotation recreation requests."), frappe.PermissionError)
	if not frappe.has_permission("Quotation", "read"):
		frappe.throw(_("You do not have permission to read Quotations."), frappe.PermissionError)
	if not frappe.has_permission("Customer", "read"):
		frappe.throw(_("You do not have permission to read Customers."), frappe.PermissionError)


def _quotation_detail(doc):
	if not doc:
		return None
	fields = [
		"name", "docstatus", "status", "quotation_to", "party_name", "customer_name", "company",
		"transaction_date", "valid_till", "currency", "selling_price_list", "grand_total", "net_total",
		"total_taxes_and_charges", "custom_metal_price_invalidated", "custom_recreated_from_quotation",
	]
	data = {field: doc.get(field) for field in fields if doc.meta.has_field(field)}
	data["items"] = [{
		"item_code": item.item_code, "item_name": item.item_name, "qty": item.qty, "uom": item.uom,
		"price_list_rate": item.price_list_rate, "rate": item.rate, "amount": item.amount,
	} for item in doc.items]
	return data


@frappe.whitelist()
def get_quotation_details(request_name):
	request = _get_manager_request(request_name)
	original = frappe.get_doc("Quotation", request.original_quotation)
	replacement = frappe.get_doc("Quotation", request.replacement_quotation) if request.replacement_quotation else None
	if not frappe.has_permission("Quotation", "read", doc=original) or (
		replacement and not frappe.has_permission("Quotation", "read", doc=replacement)
	):
		frappe.throw(_("You do not have permission to view these Quotations."), frappe.PermissionError)
	customer = frappe.get_doc("Customer", request.customer)
	if not frappe.has_permission("Customer", "read", doc=customer):
		frappe.throw(_("You do not have permission to view this Customer."), frappe.PermissionError)
	response = frappe.get_all("Customer Quotation Response", filters={"recreation_request": request.name},
		fields=["response_type", "response_time", "source", "processing_status", "error_message"],
		order_by="response_time desc", limit_page_length=1)
	return {
		"request": {
			"name": request.name, "creation": request.creation, "request_status": request.request_status,
			"approval_status": request.approval_status, "customer_response_at": request.customer_response_at,
			"approved_by": request.approved_by, "approved_at": request.approved_at,
			"rejection_reason": request.rejection_reason, "old_total": request.old_total,
			"new_total": request.new_total, "price_difference": (request.new_total or 0) - (request.old_total or 0),
			"currency": request.currency, "response": response[0] if response else {"response_type": "Pending"},
		},
		"customer": {"name": customer.name, "customer_name": customer.customer_name,
			"email": request.customer_email, "mobile_no": customer.get("mobile_no")},
		"original": _quotation_detail(original),
		"replacement": _quotation_detail(replacement),
	}


@frappe.whitelist()
def get_customer_email_history(request_name):
	request = _get_manager_request(request_name)
	quotation_names = [request.original_quotation]
	if request.replacement_quotation:
		quotation_names.append(request.replacement_quotation)
	queues = frappe.get_all("Email Queue", filters={"reference_doctype": "Quotation", "reference_name": ["in", quotation_names]},
		fields=["name", "creation", "modified", "sender", "status", "error", "message_id", "reference_name", "communication", "message"],
		order_by="creation asc", limit_page_length=0)
	queue_names = [queue.name for queue in queues]
	recipients = frappe.get_all("Email Queue Recipient", filters={"parent": ["in", queue_names]},
		fields=["parent", "recipient", "status", "error"], limit_page_length=0) if queue_names else []
	recipients_by_queue = {}
	for recipient in recipients:
		recipients_by_queue.setdefault(recipient.parent, []).append(recipient.as_dict())
	communication_names = [queue.communication for queue in queues if queue.communication]
	communications = frappe.get_all("Communication", filters={"name": ["in", communication_names]},
		fields=["name", "subject", "content", "communication_date", "sent_or_received", "sender", "recipients", "message_id", "delivery_status"],
		limit_page_length=0) if communication_names else []
	communication_by_name = {comm.name: comm for comm in communications}
	history = []
	for queue in queues:
		comm = communication_by_name.get(queue.communication)
		history.append({
			"kind": "Outgoing Email Queue", "name": queue.name,
			"date": (comm.communication_date if comm and comm.communication_date else (queue.modified if queue.status == "Sent" else queue.creation)),
			"subject": comm.subject if comm else _("Quotation price change email"),
			"body": comm.content if comm else queue.message, "message_id": queue.message_id,
			"sender": queue.sender, "recipients": recipients_by_queue.get(queue.name, []),
			"status": queue.status, "error": queue.error, "quotation": queue.reference_name,
		})
	# Include authenticated incoming Communication records attached to either quote.
	for comm in frappe.get_all("Communication", filters={"reference_doctype": "Quotation", "reference_name": ["in", quotation_names], "sent_or_received": "Received"},
		fields=["name", "subject", "content", "communication_date", "sent_or_received", "sender", "recipients", "message_id", "delivery_status", "reference_name"],
		order_by="communication_date asc", limit_page_length=0):
		history.append({"kind": "Incoming Customer Email", "name": comm.name, "date": comm.communication_date,
			"subject": comm.subject, "body": comm.content, "message_id": comm.message_id,
			"sender": comm.sender, "recipients": comm.recipients, "status": comm.delivery_status or "Received",
			"quotation": comm.reference_name})
	for response in frappe.get_all("Customer Quotation Response", filters={"recreation_request": request.name},
		fields=["name", "response_type", "response_time", "source", "email_subject", "email_body", "email_message_id", "processing_status", "error_message"],
		order_by="response_time asc", limit_page_length=0):
		history.append({"kind": "Customer Response", "name": response.name, "date": response.response_time,
			"subject": response.email_subject or response.response_type, "body": response.email_body or response.source,
			"message_id": response.email_message_id, "status": response.processing_status,
			"response": response.response_type, "error": response.error_message})
	history.sort(key=lambda row: str(row.get("date") or ""))
	return history


@frappe.whitelist()
def dashboard_approve_request(request_name):
	_assert_dashboard_access(write=True)
	return approve_request(request_name)


@frappe.whitelist()
def dashboard_reject_request(request_name, reason):
	_assert_dashboard_access(write=True)
	return reject_request(request_name, reason)
