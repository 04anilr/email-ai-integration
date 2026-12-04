app_name = "custom_app"
app_title = "papl"
app_publisher = "papl"
app_description = "papl"
app_email = "papl5434@gmail.com"
app_license = "mit"

doc_events = {
	"Item Price": {
		"before_insert": "custom_app.metal_price.require_confirmed_metal_price_creation",
		"on_update": "custom_app.metal_price.on_item_price_update",
	},
	"Quotation": {
		"before_insert": "custom_app.quotation_reminders.set_default_quotation_validity",
		"validate": "custom_app.metal_price.preserve_quotation_invalidation",
		"before_submit": "custom_app.metal_price.prevent_invalidated_quotation_submission",
	},
	"Payment Entry": {
		"on_submit": "custom_app.payment_tracking.on_payment_voucher_change",
		"on_cancel": "custom_app.payment_tracking.on_payment_voucher_change",
		"on_update_after_submit": "custom_app.payment_tracking.on_payment_voucher_change",
	},
	"Journal Entry": {
		"on_submit": "custom_app.payment_tracking.on_payment_voucher_change",
		"on_cancel": "custom_app.payment_tracking.on_payment_voucher_change",
		"on_update_after_submit": "custom_app.payment_tracking.on_payment_voucher_change",
	},
	"Unreconcile Payment": {
		"on_submit": "custom_app.payment_tracking.on_unreconcile_payment_submit",
	},
	"Sales Invoice": {
		"on_submit": "custom_app.payment_tracking.on_sales_invoice_submit",
		"on_cancel": "custom_app.payment_tracking.on_sales_invoice_submit",
	},
	"Communication": {
		"after_insert": "custom_app.quotation_recreation.on_communication_received",
	},
}

doctype_js = {
	"Communication": "public/js/communication_email_classification.js",
	"Email Quotation Request": "public/js/email_quotation_request.js",
}

after_migrate = "custom_app.setup.after_migrate"

scheduler_events = {
	"daily": [
		"custom_app.quotation_reminders.send_due_quotation_reminders",
		"custom_app.payment_tracking.sync_email_delivery_statuses",
	],
}

page_js = {
	"quotation-recreation-approval": "public/js/quotation_recreation_approval.js",
}

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "custom_app",
# 		"logo": "/assets/custom_app/logo.png",
# 		"title": "papl",
# 		"route": "/custom_app",
# 		"has_permission": "custom_app.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/custom_app/css/custom_app.css"
# app_include_js = "/assets/custom_app/js/custom_app.js"

# include js, css files in header of web template
# web_include_css = "/assets/custom_app/css/custom_app.css"
# web_include_js = "/assets/custom_app/js/custom_app.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "custom_app/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "custom_app/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "custom_app.utils.jinja_methods",
# 	"filters": "custom_app.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "custom_app.install.before_install"
# after_install = "custom_app.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "custom_app.uninstall.before_uninstall"
# after_uninstall = "custom_app.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "custom_app.utils.before_app_install"
# after_app_install = "custom_app.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "custom_app.utils.before_app_uninstall"
# after_app_uninstall = "custom_app.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "custom_app.build.after_build"

# To hook into the build process of other apps
# The list of apps being built is passed as an argument

# after_app_build = "custom_app.build.after_app_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "custom_app.notifications.get_notification_config"

# Awesome Bar
# -----------
# Extra search results: list of dicts with label, description, route, index.
# route: ["List", "ToDo"], "/desk/docs/some/page", or "https://example.com"
# awesomebar_search = ["custom_app.search.awesomebar_results"]

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"custom_app.tasks.all"
# 	],
# 	"daily": [
# 		"custom_app.tasks.daily"
# 	],
# 	"hourly": [
# 		"custom_app.tasks.hourly"
# 	],
# 	"weekly": [
# 		"custom_app.tasks.weekly"
# 	],
# 	"monthly": [
# 		"custom_app.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "custom_app.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "custom_app.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "custom_app.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["custom_app.utils.before_request"]
# after_request = ["custom_app.utils.after_request"]

# Job Events
# ----------
# before_job = ["custom_app.utils.before_job"]
# after_job = ["custom_app.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"custom_app.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

