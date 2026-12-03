"""Install custom_app features without replacing existing setup behavior."""

import frappe

def after_migrate():
	from custom_app.metal_price import install_custom_fields as install_metal_price_fields
	from custom_app.payment_tracking import ensure_payment_statement_print_format
	from custom_app.quotation_recreation import install_custom_fields as install_recreation_fields

	install_metal_price_fields()
	install_recreation_fields()
	ensure_payment_statement_print_format()
	ensure_quotation_approval_web_page()


def ensure_quotation_approval_web_page():
	"""Keep the approval dashboard packaged as a native Web Page record."""
	from pathlib import Path

	app_path = Path(__file__).parent
	markup = app_path.joinpath("templates", "quotation_approval_dashboard.html").read_text()
	javascript = app_path.joinpath("public", "js", "quotation_approval_dashboard.js").read_text()
	css = app_path.joinpath("public", "css", "quotation_approval_dashboard.css").read_text()
	html = (
		markup
		+ "\n<style>\n" + css + "\n</style>\n<script>\n"
		+ "window.addEventListener('load', function () {\n"
		+ javascript
		+ "\n});\n</script>"
	)
	page_name = frappe.db.get_value("Web Page", {"route": "quotation-approval-dashboard"}, "name")
	values = {
		"doctype": "Web Page",
		"title": "Quotation Approval Dashboard",
		"route": "quotation-approval-dashboard",
		"published": 1,
		"content_type": "HTML",
		"main_section_html": html,
		"javascript": "",
		"css": "",
		"insert_style": 0,
		"full_width": 1,
		"show_title": 0,
		"module": "papl",
		"context_script": "",
		"meta_title": "Quotation Approval Dashboard",
		"meta_description": "Manager dashboard for customer quotation recreation approval requests.",
	}
	if page_name:
		page = frappe.get_doc("Web Page", page_name)
		page.update(values)
		page.save(ignore_permissions=True)
	else:
		frappe.get_doc(values).insert(ignore_permissions=True)
