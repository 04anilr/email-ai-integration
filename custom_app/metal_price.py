"""Metal price increase handling for ERPNext Item Price records."""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

logger = frappe.logger("custom_app.metal_price")

PRICE_CONTEXT_FIELDS = (
	"item_code", "price_list", "customer", "supplier", "currency", "uom",
	"batch_no", "packing_unit", "valid_from", "valid_upto",
)


@frappe.whitelist()
def update_metal_item_price(context, rate, confirm_create=False):
	"""Update one exact Item Price in place; create only after explicit confirmation."""
	if isinstance(context, str):
		context = frappe.parse_json(context)
	context = {field: context.get(field) for field in PRICE_CONTEXT_FIELDS}
	context["packing_unit"] = context.get("packing_unit") or 0
	item = frappe.get_doc("Item", context.get("item_code"))
	if not item.get("custom_metal_name"):
		frappe.throw(_("The selected Item is not configured as a metal."))
	if not context.get("item_code") or not context.get("price_list") or not context.get("currency"):
		frappe.throw(_("Item Code, Price List, and Currency are required."))

	matches = frappe.db.sql(
		"""select name from `tabItem Price`
		where item_code = %(item_code)s and price_list = %(price_list)s
		and ifnull(customer, '') = %(customer)s and ifnull(supplier, '') = %(supplier)s
		and ifnull(currency, '') = %(currency)s and ifnull(uom, '') = %(uom)s
		and ifnull(batch_no, '') = %(batch_no)s and ifnull(packing_unit, 0) = %(packing_unit)s
		and ifnull(valid_from, '') = %(valid_from)s and ifnull(valid_upto, '') = %(valid_upto)s
		order by name""",
		{key: (str(value) if value is not None else "") for key, value in context.items()},
		pluck="name",
	)
	if len(matches) > 1:
		frappe.throw(_("Ambiguous pricing context: {0} exact Item Price records match: {1}").format(len(matches), ", ".join(matches)))
	if len(matches) == 1:
		doc = frappe.get_doc("Item Price", matches[0])
		previous_rate = doc.price_list_rate
		doc.price_list_rate = rate
		doc.save()
		return {"status": "updated", "name": doc.name, "previous_rate": previous_rate, "rate": doc.price_list_rate}

	if not cint(confirm_create):
		return {"status": "confirmation_required", "message": _("No exact Item Price exists. Confirm creation to add a new record.")}
	frappe.flags.confirm_metal_item_price_creation = True
	try:
		doc = frappe.get_doc({"doctype": "Item Price", **context, "price_list_rate": rate})
		doc.insert()
	finally:
		frappe.flags.confirm_metal_item_price_creation = False
	return {"status": "created", "name": doc.name, "rate": doc.price_list_rate}


def require_confirmed_metal_price_creation(doc, method=None):
	"""Block implicit Item Price insertion for metal Items without user confirmation."""
	if not doc.item_code or not frappe.db.exists("Item", {"name": doc.item_code, "custom_metal_name": ["is", "set"]}):
		return
	if getattr(frappe.flags, "confirm_metal_item_price_creation", False):
		return
	frappe.throw(_("Metal Item Price records must be created through the confirmed Metal Price update flow."))


def install_custom_fields():
	"""Add an explicit metal classification field to Items."""
	create_custom_fields(
		{
			"Item": [
				{
					"fieldname": "custom_metal_name",
					"label": _("Metal Name"),
					"fieldtype": "Data",
					"insert_after": "item_group",
					"description": _("Set this for items whose quotations should be invalidated when metal pricing increases."),
				}
			],
			"Quotation": [
				{
					"fieldname": "custom_metal_price_invalidated",
					"label": _("Invalidated Due to Metal Price Increase"),
					"fieldtype": "Check",
					"default": "0",
					"insert_after": "status",
					"read_only": 1,
					"no_copy": 1,
					"in_list_view": 1,
					"description": _("This Draft quotation is no longer valid and cannot be submitted."),
				}
			],
		},
		update=True,
	)


def on_item_price_update(doc, method=None):
	"""Queue processing only when an existing selling Item Price increases."""
	previous = doc.get_doc_before_save()
	if not previous or not doc.selling or flt(doc.price_list_rate) <= flt(previous.price_list_rate):
		return
	changed_context = _normalized_price_context(doc)
	old_context = _normalized_price_context(previous)
	if changed_context != old_context:
		logger.warning("Price increase has changed pricing scope; not evaluating quotations: item_price=%s old=%s new=%s", doc.name, old_context, changed_context)
		return

	frappe.enqueue(
		"custom_app.metal_price.process_price_increase",
		queue="long",
		job_id=f"metal-price-increase:{doc.name}:{doc.modified}",
		docname=doc.name,
		old_price=flt(previous.price_list_rate),
		new_price=flt(doc.price_list_rate),
		price_update_id=doc.modified,
		context=changed_context,
		enqueue_after_commit=True,
	)


def _normalized_price_context(doc):
	context = {field: doc.get(field) for field in PRICE_CONTEXT_FIELDS}
	for field in ("customer", "supplier", "currency", "uom", "batch_no"):
		context[field] = context[field] or ""
	context["packing_unit"] = flt(context.get("packing_unit"))
	for field in ("valid_from", "valid_upto"):
		context[field] = str(getdate(context[field])) if context.get(field) else ""
	return context


def process_price_increase(docname, old_price, new_price, price_update_id, context):
	"""Invalidate only Draft quotations whose effective price was this Item Price."""
	logger.info("Metal price event started: item_price=%s update=%s", docname, price_update_id)
	price = frappe.get_doc("Item Price", docname)
	item = frappe.get_doc("Item", price.item_code)
	metal_name = item.get("custom_metal_name")
	if not metal_name:
		message = _("Metal price update {0} was not processed: Item {1} has no Metal Name.").format(
			docname, item.name
		)
		logger.error(message)
		frappe.log_error(message, _("Metal price update missing Metal Name"))
		return

	quotation_names = frappe.get_all(
		"Quotation Item",
		filters={"item_code": item.name, "parenttype": "Quotation"},
		pluck="parent",
		distinct=True,
	)
	if not quotation_names:
		logger.info("No quotations contain repriced item=%s", item.name)
		return

	# Exclude submitted and cancelled documents before loading or writing any quotation.
	draft_names = frappe.get_all(
		"Quotation",
		filters={"name": ["in", quotation_names], "docstatus": 0},
		pluck="name",
	)
	for quotation_name in draft_names:
		quotation = frappe.get_doc("Quotation", quotation_name)
		selected_rows, reason = _get_affected_quotation_rows(quotation, price, context, old_price)
		if not selected_rows:
			logger.info("Quotation skipped: quotation=%s item_price=%s reason=%s", quotation_name, price.name, reason)
			continue
		logger.info("Quotation selected: quotation=%s item_price=%s reason=%s rows=%s", quotation_name, price.name, reason, selected_rows)
		process_quotation(quotation_name, item.name, metal_name, old_price, new_price,
			price.price_list, price.customer, price_update_id, price.name)


def _get_affected_quotation_rows(quotation, changed_price, context, old_price):
	"""Use ERPNext's resolver to prove the changed record supplied each quote row's old price."""
	if quotation.selling_price_list != context.get("price_list"):
		return [], "different Price List"
	if quotation.get("price_list_currency") != context.get("currency"):
		return [], "different currency"
	if context.get("customer") and quotation.quotation_to == "Customer" and quotation.party_name != context.get("customer"):
		return [], "different customer-specific price"
	if context.get("supplier") or context.get("batch_no"):
		return [], "supplier/batch-specific Item Price cannot be safely resolved for Quotation"

	from erpnext.stock.get_item_details import get_item_price, get_prices_fitting_packing_unit

	matches = []
	for row in quotation.items:
		if row.item_code != changed_price.item_code:
			continue
		row_batch = row.get("batch_no")
		if row_batch:
			return [], "Quotation row has batch context unsupported by its standard resolver"
		args = frappe._dict({
			"price_list": quotation.selling_price_list,
			"customer": quotation.party_name if quotation.quotation_to == "Customer" else None,
			"uom": row.uom,
			"transaction_date": quotation.transaction_date,
			"batch_no": None,
		})
		resolved = get_item_price(args, row.item_code)
		resolved = get_prices_fitting_packing_unit(resolved, flt(row.qty) * flt(row.conversion_factor or 1))
		if not resolved or resolved[0][0] != changed_price.name:
			continue
		# The resolver now sees the updated Item Price rate. Record identity proves
		# the changed record is currently selected; the quotation row preserves
		# the previous effective rate we need to compare against the captured old rate.
		if flt(row.price_list_rate) != flt(old_price):
			continue
		matches.append(row.name)
	return matches, ("ERPNext selected changed Item Price at previous rate" if matches else "changed record was not the effective price at the quotation date/UOM/quantity")


def process_quotation(
	quotation_name,
	item_code,
	metal_name,
	old_price,
	new_price,
	price_list,
	price_customer,
	price_update_id,
	price_docname,
):
	"""Preserve and invalidate a matching Draft quotation, then notify its customer."""
	logger.info("Quotation processing started: quotation=%s item=%s", quotation_name, item_code)
	quotation = frappe.get_doc("Quotation", quotation_name)
	if quotation.docstatus != 0:
		logger.info("Non-Draft quotation ignored without changes: quotation=%s", quotation.name)
		return
	if quotation.selling_price_list != price_list:
		return
	if price_customer and quotation.party_name != price_customer:
		return
	if frappe.db.exists(
		"Metal Price Change Notification",
		{"original_quotation": quotation_name, "item_code": item_code, "price_update_id": price_update_id},
	):
		logger.info("Quotation processing deduplicated: quotation=%s update=%s", quotation_name, price_update_id)
		return
	if quotation.get("custom_metal_price_invalidated") and frappe.db.exists(
		"Metal Price Change Notification", {"original_quotation": quotation_name, "item_code": item_code}
	):
		logger.info("Already-invalidated quotation ignored: quotation=%s", quotation.name)
		return
	log = frappe.get_doc(
		{
			"doctype": "Metal Price Change Notification",
			"customer": quotation.party_name if quotation.quotation_to == "Customer" else None,
			"original_quotation": quotation.name,
			"item_code": item_code,
			"item_price": price_docname,
			"price_update_id": price_update_id,
			"metal_name": metal_name,
			"previous_metal_price": old_price,
			"new_metal_price": new_price,
			"price_increase_percentage": ((new_price - old_price) / old_price * 100) if old_price else 0,
			"notification_date": now_datetime(),
			"email_status": "Not Sent",
			"quotation_cancellation_status": "Pending",
		}
	)
	try:
		# Draft quotations cannot be cancelled with doc.cancel(); preserve their
		# original data and block subsequent submission with the invalidation flag.
		quotation.custom_metal_price_invalidated = 1
		quotation.save(ignore_permissions=True)
		log.quotation_cancellation_status = "Invalidated"
		log.insert(ignore_permissions=True)
		logger.info("Notification log created: notification=%s quotation=%s", log.name, quotation.name)
		send_customer_email(quotation, log)
	except Exception:
		log.quotation_cancellation_status = "Failed"
		log.error_message = frappe.get_traceback()
		if not log.is_new():
			log.save(ignore_permissions=True)
		logger.exception("Metal price quotation processing failed: quotation=%s", quotation_name)
		frappe.log_error(frappe.get_traceback(), _("Metal price quotation processing failed: {0}").format(quotation_name))


def preserve_quotation_invalidation(doc, method=None):
	"""Do not allow a normal document edit to clear an existing invalidation flag."""
	previous = doc.get_doc_before_save()
	if previous and previous.get("custom_metal_price_invalidated"):
		doc.custom_metal_price_invalidated = 1


def prevent_invalidated_quotation_submission(doc, method=None):
	"""Block submission of Draft quotations invalidated after a metal price increase."""
	if doc.get("custom_metal_price_invalidated"):
		frappe.throw(
			_("This quotation was invalidated after a metal price increase. Create a new quotation with current prices.")
		)


def send_customer_email(quotation, log):
	logger.info("Customer email stage started: quotation=%s notification=%s", quotation.name, log.name)
	customer = quotation.party_name if quotation.quotation_to == "Customer" else None
	if not customer:
		log.email_status = "Skipped"
		log.error_message = _("Quotation is not addressed to a Customer.")
		log.save(ignore_permissions=True)
		return

	email = frappe.db.get_value("Customer", customer, "email_id") or quotation.contact_email
	log.customer_email = email
	if not email or not frappe.utils.validate_email_address(email, throw=False):
		log.email_status = "Failed"
		log.error_message = _("Customer has no valid email address.")
		log.save(ignore_permissions=True)
		return

	company = frappe.db.get_value("Company", quotation.company, "company_name") or quotation.company
	try:
		from custom_app.quotation_recreation import get_or_create_recreation_request, get_response_links

		request, raw_token = get_or_create_recreation_request(log, quotation)
		links = get_response_links(request, raw_token)
		logger.info(
			"Calling frappe.sendmail: customer=%s quotation=%s recipient=%s",
			customer,
			quotation.name,
			email,
		)
		queue = frappe.sendmail(
			recipients=[email],
			subject=_("Important: Your Quotation Is No Longer Valid Due to Metal Price Increase"),
			message=_(
				"Dear {customer_name},<br><br>We would like to inform you that the price of {metal_name} has increased.<br><br>"
				"Due to this price change, your previous quotation ({quotation_id}) is no longer valid and has been cancelled.<br><br>"
				"Please use the secure links below to request a new quotation using the latest updated metal prices:<br>"
				"<a href=\"{yes_url}\">YES, create a new quotation</a><br>"
				"<a href=\"{no_url}\">NO, I do not need a new quotation</a><br><br>"
				"To reply by email, send exactly YES or NO to us: <a href=\"{reply_yes}\">YES by email</a> | "
				"<a href=\"{reply_no}\">NO by email</a><br><br>"
				"Thank you for your understanding.<br><br>Best Regards,<br>{company_name}"
			).format(
				customer_name=frappe.utils.escape_html(quotation.customer_name or customer),
				metal_name=frappe.utils.escape_html(log.metal_name),
				quotation_id=frappe.utils.escape_html(quotation.name),
				yes_url=frappe.utils.escape_html(links["yes"]),
				no_url=frappe.utils.escape_html(links["no"]),
				reply_yes=frappe.utils.escape_html(links["reply_yes"]),
				reply_no=frappe.utils.escape_html(links["reply_no"]),
				company_name=frappe.utils.escape_html(company),
			),
			reference_doctype="Quotation",
			reference_name=quotation.name,
			delayed=True,
		)
		if not queue or not getattr(queue, "name", None):
			frappe.throw(_("Frappe did not create an Email Queue record for this notification."))
		if not frappe.db.exists("Email Queue", queue.name):
			frappe.throw(_("Frappe returned Email Queue {0}, but it was not persisted.").format(queue.name))

		log.email_status = "Queued"
		log.email_queue = queue.name
		log.error_message = None
		log.save(ignore_permissions=True)
		logger.info(
			"Email Queue created: queue=%s customer=%s quotation=%s",
			queue.name,
			customer,
			quotation.name,
		)
	except Exception:
		log.email_status = "Failed"
		log.error_message = frappe.get_traceback()
		log.save(ignore_permissions=True)
		logger.exception("Email Queue creation failed: customer=%s quotation=%s", customer, quotation.name)
		frappe.log_error(log.error_message, _("Metal price notification email failed"))
