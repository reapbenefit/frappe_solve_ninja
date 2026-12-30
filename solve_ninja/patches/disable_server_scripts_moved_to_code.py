import frappe

# These now live in the app. Members are cleaned up by CustomUser.on_trash.
SCRIPTS = (
	"get_ninja_stats",
	"get_interactive_events",
	"Health Check",
	"Mentorship Request Token",
	"delete_user_metadata",
)


def execute():
	for name in frappe.get_all("Server Script", {"name": ["in", SCRIPTS], "disabled": 0}, pluck="name"):
		frappe.db.set_value("Server Script", name, "disabled", 1)
	frappe.client_cache.delete_value("server_script_map")
