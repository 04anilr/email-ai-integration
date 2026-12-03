from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, nowdate

from custom_app.payment_tracking import (
	_get_voucher_invoice_references,
	get_invoice_payment_snapshot,
	get_payment_event_key,
)
from custom_app.quotation_reminders import (
	_is_pending_quotation,
	_reminder_email_already_created,
	set_default_quotation_validity,
)


class TestQuotationRemindersAndPaymentSnapshots(FrappeTestCase):
	def test_new_customer_quotation_gets_seven_day_default(self):
		doc = frappe._dict(quotation_to="Customer", transaction_date="2026-02-01", valid_till=None)
		set_default_quotation_validity(doc)
		self.assertEqual(str(doc.valid_till), "2026-02-08")

	def test_explicit_quotation_expiry_is_preserved(self):
		doc = frappe._dict(quotation_to="Customer", transaction_date="2026-02-01", valid_till="2026-02-20")
		set_default_quotation_validity(doc)
		self.assertEqual(str(doc.valid_till), "2026-02-20")

	def test_queued_or_sent_reminder_is_not_duplicated(self):
		self.assertTrue(_reminder_email_already_created(frappe._dict(email_status="Queued")))
		self.assertTrue(_reminder_email_already_created(frappe._dict(email_status="Sent")))
		self.assertFalse(_reminder_email_already_created(frappe._dict(email_status="Failed")))

	def test_only_open_or_replied_submitted_quotes_are_pending(self):
		base = {
			"quotation_to": "Customer",
			"docstatus": 1,
			"valid_till": add_days(nowdate(), 2),
			"custom_metal_price_invalidated": 0,
		}
		for status in ("Open", "Replied"):
			self.assertTrue(_is_pending_quotation(frappe._dict({**base, "status": status})))
		for status in ("Draft", "Partially Ordered", "Ordered", "Lost", "Cancelled", "Expired"):
			self.assertFalse(_is_pending_quotation(frappe._dict({**base, "status": status})))
		self.assertFalse(_is_pending_quotation(frappe._dict({**base, "status": "Open", "docstatus": 0})))

	def test_payment_snapshot_is_idempotent_and_tracks_ledger_changes(self):
		invoice = frappe._dict(
			name="TEST-SINV-1", outstanding_amount=700, paid_amount=300, grand_total=1000,
			company="Test Company", customer="Test Customer", precision=lambda field: 2,
		)
		rows = [{
			"posting_date": "2026-02-01", "voucher_type": "Payment Entry", "voucher_no": "PE-1",
			"voucher_detail_no": "PE-ROW-1", "amount": -300, "account_currency": "INR",
			"amount_in_account_currency": -300,
		}]
		with patch("custom_app.payment_tracking.frappe.get_all", return_value=rows):
			first, first_key = get_invoice_payment_snapshot(invoice)
			second, second_key = get_invoice_payment_snapshot(invoice)
		self.assertEqual(first["status"], "Partially Paid")
		self.assertEqual(first["payment_status"], "Partially Paid")
		self.assertEqual(first["paid_amount"], 300)
		self.assertEqual(first_key, second_key)
		rows[0]["amount"] = -350
		with patch("custom_app.payment_tracking.frappe.get_all", return_value=rows):
			_, changed_key = get_invoice_payment_snapshot(invoice)
		self.assertNotEqual(first_key, changed_key)
		self.assertNotEqual(
			get_payment_event_key(first_key, "PE-CANCEL"),
			get_payment_event_key(first_key, "PE-ORIGINAL"),
		)

	def test_payment_voucher_collects_current_and_previous_invoice_references(self):
		current = frappe._dict(doctype="Payment Entry", references=[
			frappe._dict(reference_doctype="Sales Invoice", reference_name="SINV-NEW"),
		])
		previous = frappe._dict(references=[
			frappe._dict(reference_doctype="Sales Invoice", reference_name="SINV-OLD"),
		])
		current.get_doc_before_save = lambda: previous
		self.assertEqual(
			_get_voucher_invoice_references(current),
			{"SINV-NEW", "SINV-OLD"},
		)
