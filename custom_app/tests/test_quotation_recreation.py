from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.website.page_renderers.document_page import DocumentPage
from frappe.website.path_resolver import PathResolver

from custom_app.payment_tracking import _build_payment_email, should_send_payment_email
from custom_app.quotation_recreation import (
	_assert_manager,
	_assert_dashboard_access,
	_create_replacement_quotation,
	_dashboard_filters,
	_dashboard_where,
	get_dashboard_data,
	_request_for_token,
	_token_hash,
)


class TestQuotationRecreation(FrappeTestCase):
	def test_token_is_stored_as_hash(self):
		token = "one-time-secret-token"
		self.assertNotEqual(_token_hash(token), token)
		self.assertEqual(len(_token_hash(token)), 64)

	def test_non_manager_cannot_access_approval(self):
		with patch("custom_app.quotation_recreation.frappe.get_roles", return_value=["Sales User"]):
			with self.assertRaises(frappe.PermissionError):
				_assert_manager()

	def test_dashboard_access_requires_doctype_permissions(self):
		with patch("custom_app.quotation_recreation.frappe.get_roles", return_value=["Sales Manager"]), patch(
			"custom_app.quotation_recreation.frappe.has_permission", return_value=False
		):
			with self.assertRaises(frappe.PermissionError):
				_assert_dashboard_access()

	def test_dashboard_filters_are_validated_and_parameterized(self):
		filters = _dashboard_filters({
			"search": "SAL-QTN-2026-00003", "approval_status": "Pending",
			"customer_response": "Yes", "date_from": "2026-01-01", "company": "Example Co",
		})
		where, values = _dashboard_where(filters)
		self.assertIn("r.replacement_quotation LIKE %s", where)
		self.assertIn("q.company = %s", where)
		self.assertTrue(any("SAL-QTN-2026-00003" in value for value in values if isinstance(value, str)))
		self.assertIn("Example Co", values)
		with self.assertRaises(frappe.ValidationError):
			_dashboard_filters({"approval_status": "DROP TABLE Quotation"})

	def test_custom_dashboard_route_resolves_to_website_template(self):
		_, renderer = PathResolver("quotation-approval-dashboard").resolve()
		self.assertIsInstance(renderer, DocumentPage)
		self.assertEqual(renderer.doctype, "Web Page")
		page = frappe.get_doc("Web Page", renderer.docname)
		self.assertIn('id="quotation-approval-dashboard"', page.main_section_html)
		self.assertIn("get_dashboard_data", page.main_section_html)
		self.assertIn("quotation_recreation.dashboard_approve_request", page.main_section_html)
		self.assertIn(".qad-shell", page.main_section_html)
		context = frappe._dict()
		page.get_context(context)
		self.assertEqual(context.title, "Quotation Approval Dashboard")

	def test_dashboard_pagination_queries_real_site_schema(self):
		with patch("custom_app.quotation_recreation._assert_dashboard_access"):
			result = get_dashboard_data(filters={"search": "qad-no-such-quotation-record"}, page=1, page_size=20)
		self.assertEqual(result["total"], 0)
		self.assertEqual(result["rows"], [])
		self.assertEqual(result["page_size"], 20)

	def test_invalid_response_token_is_rejected(self):
		with patch("custom_app.quotation_recreation.frappe.db.get_value", return_value=None):
			with self.assertRaises(frappe.PermissionError):
				_request_for_token("not-a-valid-token")

	def test_replacement_is_a_new_draft_with_resolved_current_rate(self):
		original = frappe._dict(name="QTN-OLD", custom_metal_price_invalidated=1)
		row = frappe._dict(item_code="METAL-1", price_list_rate=200, rate=200, net_rate=200)
		quote = SimpleNamespace(
			name=None, items=[row], custom_metal_price_invalidated=1,
			set_missing_values=lambda: None,
			set_price_list_and_item_details=lambda **kwargs: row.update({"price_list_rate": 300, "rate": 300, "net_rate": 300}),
			calculate_taxes_and_totals=lambda: None,
			insert=lambda **kwargs: setattr(quote, "name", "QTN-NEW"),
		)
		with patch("custom_app.quotation_recreation.frappe.get_doc", return_value=original), patch(
			"custom_app.quotation_recreation.frappe.copy_doc", return_value=quote
		):
			created = _create_replacement_quotation(frappe._dict(original_quotation="QTN-OLD"))
		self.assertEqual(created.name, "QTN-NEW")
		self.assertEqual(quote.custom_recreated_from_quotation, "QTN-OLD")
		self.assertEqual(quote.custom_metal_price_invalidated, 0)
		self.assertEqual(row.price_list_rate, 300)

	def test_partial_payment_is_text_only_and_has_required_totals(self):
		invoice = frappe._dict(name="SINV-TEST", customer_name="Example", customer="Example", grand_total=1000,
			outstanding_amount=600, currency="INR")
		state = frappe._dict(paid_amount=400, payment_status="Partially Paid")
		subject, message, attachments = _build_payment_email(invoice, state, False, "Example Co")
		self.assertEqual(subject, "Partial Payment Received – Invoice SINV-TEST")
		self.assertEqual(attachments, [])
		self.assertIn("Invoice Amount", message)
		self.assertIn("Total Amount Received", message)
		self.assertIn("Remaining Balance", message)

	def test_final_payment_includes_official_invoice_pdf(self):
		invoice = frappe._dict(name="SINV-TEST", customer_name="Example", customer="Example", grand_total=1000,
			outstanding_amount=0, currency="INR")
		state = frappe._dict(paid_amount=1000, payment_status="Paid")
		subject, message, attachments = _build_payment_email(invoice, state, True, "Example Co")
		self.assertEqual(subject, "Payment Completed – Invoice SINV-TEST")
		self.assertEqual(attachments, [{"print_format_attachment": 1, "doctype": "Sales Invoice", "name": "SINV-TEST"}])
		self.assertIn("fully settled", message)

	def test_unpaid_and_reversal_events_do_not_send_payment_email(self):
		self.assertFalse(should_send_payment_email("Unpaid"))
		self.assertFalse(should_send_payment_email("Partially Paid", suppress_email=True))
		self.assertFalse(should_send_payment_email("Paid", prior_full_payment=True))
		self.assertTrue(should_send_payment_email("Partially Paid"))
		self.assertTrue(should_send_payment_email("Paid"))
