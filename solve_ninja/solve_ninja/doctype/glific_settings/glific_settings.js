// Copyright (c) 2025, ReapBenefit and contributors
// For license information, please see license.txt

frappe.ui.form.on("Glific Settings", {
	refresh: function (frm) {
		frm.trigger("setup_connect_btn");
	},
	setup_connect_btn: function (frm) {
		if (frm.doc.phone && frm.doc.password && !frm.is_dirty()) {
			frm.add_custom_button(__("Connect to Glific"), function () {
				frappe.call({
					method: "solve_ninja.solve_ninja.doctype.glific_settings.glific_settings.connect_to_glific",
					freeze: true,
					freeze_message: __("Connecting to Glific..."),
					callback: function (response) {
						if (response.exc) {
							return;
						}
						handle_glific_connect_response(frm, response);
					},
				});
			});
		}
	},
});

function handle_glific_connect_response(frm, response) {
	const message = (response && response.message) || {};
	if (message.mfa_required) {
		show_glific_otp_dialog(frm, message.sent_to || []);
		return;
	}
	if (message.success) {
		frm.reload_doc();
		frappe.show_alert({
			message: __("Connected to Glific successfully!"),
			indicator: "green",
		});
		return;
	}
	frappe.msgprint({
		title: __("Could not connect to Glific"),
		message: message.msg || __("Failed to connect to Glific. Please check your credentials."),
		indicator: "red",
	});
}

function show_glific_otp_dialog(frm, sent_to) {
	const channels = frappe.utils.escape_html(
		sent_to && sent_to.length ? sent_to.join(", ") : __("WhatsApp")
	);
	const dialog = new frappe.ui.Dialog({
		title: __("Enter Glific login code"),
		fields: [
			{
				fieldtype: "HTML",
				options: `<p>${__("A one-time code was sent via {0}.", [channels])}</p>`,
			},
			{
				fieldname: "otp",
				fieldtype: "Data",
				label: __("6-digit code"),
				reqd: 1,
			},
		],
		primary_action_label: __("Verify"),
		primary_action: function (values) {
			frappe.call({
				method: "solve_ninja.solve_ninja.doctype.glific_settings.glific_settings.verify_glific_otp",
				args: { otp: values.otp },
				freeze: true,
				freeze_message: __("Verifying code..."),
				callback: function (response) {
					if (response.exc) {
						return;
					}
					const message = (response && response.message) || {};
					if (message.success) {
						dialog.hide();
						frm.reload_doc();
						frappe.show_alert({
							message: __("Connected to Glific successfully!"),
							indicator: "green",
						});
						return;
					}
					frappe.msgprint({
						title: __("Could not verify code"),
						message: message.msg || __("The code is wrong or has expired."),
						indicator: "red",
					});
				},
			});
		},
		secondary_action_label: __("Resend"),
		secondary_action: function () {
			resend_glific_otp(dialog);
		},
	});

	dialog.show();
	disable_glific_resend(dialog, 30);
}

function resend_glific_otp(dialog) {
	frappe.call({
		method: "solve_ninja.solve_ninja.doctype.glific_settings.glific_settings.resend_glific_otp",
		freeze: true,
		freeze_message: __("Sending a new code..."),
		callback: function (response) {
			if (response.exc) {
				return;
			}
			const message = (response && response.message) || {};
			if (message.success) {
				dialog.hide();
				cur_frm.reload_doc();
				frappe.show_alert({
					message: __("Connected to Glific successfully!"),
					indicator: "green",
				});
				return;
			}
			if (message.mfa_required) {
				const channels = (message.sent_to && message.sent_to.length
					? message.sent_to.join(", ")
					: __("WhatsApp"));
				frappe.show_alert({
					message: __("A new code was sent via {0}.", [channels]),
					indicator: "blue",
				});
				disable_glific_resend(dialog, 30);
				return;
			}
			frappe.msgprint({
				title: __("Could not resend code"),
				message: message.msg || __("Failed to resend the Glific login code."),
				indicator: "red",
			});
		},
	});
}

function disable_glific_resend(dialog, seconds) {
	const button = dialog.get_secondary_btn();
	if (!button || !button.length) {
		return;
	}
	button.prop("disabled", true);
	let remaining = seconds;
	button.text(__("Resend in {0}s", [remaining]));
	const timer = setInterval(function () {
		remaining -= 1;
		if (remaining <= 0) {
			clearInterval(timer);
			button.prop("disabled", false);
			button.text(__("Resend"));
			return;
		}
		button.text(__("Resend in {0}s", [remaining]));
	}, 1000);
}
