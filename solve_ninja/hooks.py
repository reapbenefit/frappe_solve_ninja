from . import __version__ as app_version

app_name = "solve_ninja"
app_title = "Solve Ninja"
app_publisher = "ReapBenefit"
app_description = "This app is created to support ReapBenefit specific use cases"
app_email = "info@reapbenefit.org"
app_license = "MIT"

required_apps = ["samaaja", "eps"]

add_to_apps_screen = [
	{
		"name": "solve_ninja",
		"title": "Solve Ninja",
		"route": "/desk/solve-ninja",
		"logo": "/files/logo-vmXI3rix.png",
		"has_permission": "solve_ninja.api.check_app_permission",
	}
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/solve_ninja/css/solve_ninja.css"
# app_include_js = "/assets/solve_ninja/js/solve_ninja.js"

# include js, css files in header of web template
# web_include_css = "/assets/solve_ninja/css/solve_ninja.css"
web_include_css = "/assets/samaaja/css/leaflet.css"
web_include_js = [
	"/assets/solve_ninja/js/solve_ninja.js",
	"/assets/solve_ninja/js/consent_modal.js",
]

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "solve_ninja/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {
#     "Web Form": "public/js/web_form_override.js"
# }
# webform_include_css = {"doctype": "public/css/doctype.css"}

page_js = {
    "manage-cohort": [
        "public/js/glific_cohort_filters.js",
        "public/js/manage_cohort_page.js",
    ],
}

# include js in doctype views
doctype_js = {
    "Glific Group": [
        "public/js/glific_cohort_filters.js",
        "public/js/glific_group_form.js",
    ],
    "User": "public/js/user.js",
    "User Metadata": "public/js/user_metadata.js",
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"All": "/user-profile/me"
# }

signup_form_template = "solve_ninja/templates/signup.html"

website_route_rules = [
    {"from_route": "/user-profile/<username>", "to_route": "/user-profile"},
    {"from_route": "/campaign/<route>", "to_route": "campaign"},
    {"from_route": "/opportunity/<opportunity>", "to_route": "opportunity"},
    {"from_route": "/marketplace2.0", "to_route": "marketplace"},
    {"from_route": "/user-profile/<path:subpath>", "to_route": "/#/user-profile/{subpath}"}
    # {"from_route": "/mppoc/<path:app_path>", "to_route": "mppoc"},
    # {"from_route": "/mppoc", "to_route": "mppoc"},
   # {"from_route": "/application-for-opportunity/new/<opportunity>", "to_route": "application-for-opportunity/new"},
]

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
#	"methods": "solve_ninja.utils.jinja_methods",
#	"filters": "solve_ninja.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "solve_ninja.install.before_install"
# after_install = "solve_ninja.install.after_install"
after_migrate = ["solve_ninja.install.ensure_ninja_listing_view"]

# Uninstallation
# ------------

# before_uninstall = "solve_ninja.uninstall.before_uninstall"
# after_uninstall = "solve_ninja.uninstall.after_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "solve_ninja.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

permission_query_conditions = {
	"Mentorship Request": "solve_ninja.solve_ninja.doctype.mentorship_request.mentorship_request.get_permission_query_conditions",
}

has_permission = {
	"Mentorship Request": "solve_ninja.solve_ninja.doctype.mentorship_request.mentorship_request.has_permission",
	"Events": "solve_ninja.api.common.has_permission",
}

# DocType Class
# ---------------
# Override standard doctype classes

override_doctype_class = {
	"User": "solve_ninja.overrides.user.CustomUser",
	"User Metadata": "solve_ninja.overrides.user_metadata.CustomUserMetadata",
}

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
#	"*": {
#		"on_update": "method",
#		"on_cancel": "method",
#		"on_trash": "method"
#	}
# }

# Scheduled Tasks
# ---------------

scheduler_events = {
    "cron": {
        # 00:30 on the 1st (site timezone): month-end status/level rules, then the monthly snapshot
        "30 0 1 * *": [
            "solve_ninja.services.ninja_mis.run_monthly_job",
        ],
    },
#	"all": [
#		"solve_ninja.tasks.all"
#	],
    "daily_long": [
        "solve_ninja.doc_events.events.process_manualupload_events",
        "solve_ninja.api.leaderboard.update_user_rank",
        "solve_ninja.api.glific_sync.sync_metadata_from_bigquery",
        "solve_ninja.api.glific_sync.sync_wa_group_members_from_bigquery",
        "solve_ninja.api.glific_sync.provision_missing_users_from_bigquery_incremental",
        "solve_ninja.doc_events.events.update_all_user_headlines_daily",
        "solve_ninja.doc_events.follow.recount_all_follow_counts",
        "solve_ninja.solve_ninja.doctype.solve_event.solve_event.cleanup_completed_event_keywords",
        "solve_ninja.solve_ninja.doctype.glific_wa_group.glific_wa_group.scheduled_sync_glific_wa_groups_metadata",
    ],
    "hourly_long": [
        "solve_ninja.services.user.user_manager.generate_user_summary_scheduler_",
        "solve_ninja.services.badge_lines.generate_pending_badge_lines",
    ],
#	"weekly": [
#		"solve_ninja.tasks.weekly"
#	],
#	"monthly": [
#		"solve_ninja.tasks.monthly"
#	],
}

# Testing
# -------

# before_tests = "solve_ninja.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
#	"frappe.desk.doctype.event.event.get_events": "solve_ninja.event.get_events"
# }
#
override_whitelisted_methods = {
    "frappe.handler.upload_file": "solve_ninja.overrides.handle.upload_file",
    # Old Server Script addresses, still used by the WhatsApp flows and uptime checks
    "get_events_list": "solve_ninja.api.v1.solve_event.get_events_list",
    "get_ninja_stats": "solve_ninja.api.user.get_ninja_stats",
    "health": "solve_ninja.api.common.health",
}


# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
#	"Task": "solve_ninja.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]


# User Data Protection
# --------------------

# user_data_fields = [
#	{
#		"doctype": "{doctype_1}",
#		"filter_by": "{filter_by}",
#		"redact_fields": ["{field_1}", "{field_2}"],
#		"partial": 1,
#	},
#	{
#		"doctype": "{doctype_2}",
#		"filter_by": "{filter_by}",
#		"partial": 1,
#	},
#	{
#		"doctype": "{doctype_3}",
#		"strict": False,
#	},
#	{
#		"doctype": "{doctype_4}"
#	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
#	"solve_ninja.auth.validate"
# ]
doc_events = {
    "Events": {
        "on_update": [
            "solve_ninja.doc_events.events.update_subcategory",
            "solve_ninja.doc_events.events.update_ninja_profile_hook",
            "solve_ninja.doc_events.energy_point_log.send_badge_notification_on_update",
        ],
        "after_insert": [
			"solve_ninja.doc_events.events.after_insert",
			"solve_ninja.doc_events.energy_point_log.send_badge_notification_after_insert",
		],
        "on_trash": "solve_ninja.doc_events.events.on_trash",
    },
    "User": {
        "validate": "solve_ninja.doc_events.user.regenerate_username_on_firstname_change",
        "after_insert": "solve_ninja.doc_events.user.after_insert",
        "after_rename": "solve_ninja.doc_events.user.after_rename",
        "on_update": "solve_ninja.doc_events.user.on_user_update",
    },
    "Organization":{
        "before_save":"solve_ninja.api.common.update_organization_id_case"
    },
    "User Metadata": {
        "validate": "solve_ninja.doc_events.user_metadata.on_save"
    },
    "Energy Point Log": {
        "after_insert": "solve_ninja.doc_events.energy_point_log.handle_energy_point_log"
    },
    "Follow": {
        "after_insert": "solve_ninja.doc_events.follow.after_insert",
        "on_trash": "solve_ninja.doc_events.follow.on_trash",
    },
}

ignore_links_on_delete = [
    "Event Source Metadata",
    "Login OTP",
    "Chat History",
    "OAuth Bearer Token",
    "Ninja Lifecycle Log",
    "Ninja Monthly Snapshot",
    "User Consent",
]
