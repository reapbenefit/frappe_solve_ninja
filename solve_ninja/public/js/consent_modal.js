// Reusable Web Consent Modal for Web Signup and Post-Login Consent Gate
// Captures explicit self-declared age band (18_plus | under_18) and routes
// Adult (adult_self) or Minor (guardian -> student_self) flows via channel="web_app".
(function () {
	var MODAL_ID = "solve-ninja-consent-modal";

	function escapeHtml(value) {
		if (value === null || value === undefined) {
			return "";
		}
		if (window.frappe && frappe.utils && typeof frappe.utils.escape_html === "function") {
			return frappe.utils.escape_html(String(value));
		}
		return String(value)
			.replace(/&/g, "&amp;")
			.replace(/</g, "&lt;")
			.replace(/>/g, "&gt;")
			.replace(/"/g, "&quot;")
			.replace(/'/g, "&#39;");
	}

	function sanitizeContent(html) {
		if (!html) {
			return "";
		}
		if (window.frappe && frappe.utils && typeof frappe.utils.xss_sanitise === "function") {
			return frappe.utils.xss_sanitise(html);
		}
		return String(html).replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, "");
	}

	function normalizeDocumentsPayload(raw) {
		var docsByType = {};
		var list = [];

		if (Array.isArray(raw)) {
			list = raw;
		} else if (raw && typeof raw === "object") {
			if (Array.isArray(raw.documents)) {
				list = raw.documents;
			} else {
				["Adult", "Guardian", "Student"].forEach(function (docType) {
					if (raw[docType] && typeof raw[docType] === "object") {
						docsByType[docType] = raw[docType];
					} else if (
						raw[docType.toLowerCase()] &&
						typeof raw[docType.toLowerCase()] === "object"
					) {
						docsByType[docType] = raw[docType.toLowerCase()];
					}
				});
			}
		}

		list.forEach(function (doc) {
			if (doc && doc.document_type) {
				docsByType[doc.document_type] = doc;
			}
		});

		return docsByType;
	}

	function hasRequiredDocs(docsByType) {
		return Boolean(docsByType.Adult || (docsByType.Guardian && docsByType.Student));
	}

	function fetchActiveDocuments(onSuccess, onUnavailable) {
		frappe.call({
			type: "GET",
			method: "solve_ninja.api.consent.get_active_consent_documents",
			callback: function (r) {
				var docsByType = normalizeDocumentsPayload(r && r.message);
				if (!hasRequiredDocs(docsByType)) {
					onUnavailable();
					return;
				}
				onSuccess(docsByType);
			},
			error: function () {
				onUnavailable();
			},
		});
	}

	function renderDocumentCard(doc) {
		if (!doc) {
			return '<div class="alert alert-warning">' + __("Consent document is currently unavailable.") + "</div>";
		}

		var parts = [];
		parts.push('<div class="border rounded p-3 mb-3 bg-light" style="max-height: 260px; overflow-y: auto;">');
		parts.push(
			'<div class="d-flex justify-content-between align-items-center mb-2">' +
				"<strong>" + escapeHtml(doc.title || doc.document_type) + "</strong>" +
				(doc.version
					? '<span class="badge badge-secondary">' + escapeHtml(doc.version) + "</span>"
					: "") +
			"</div>"
		);

		if (doc.content) {
			parts.push('<div class="small consent-doc-content">' + sanitizeContent(doc.content) + "</div>");
		}
		if (doc.file) {
			parts.push(
				'<div class="mt-2">' +
					'<a href="' + escapeHtml(doc.file) + '" target="_blank" rel="noopener noreferrer">' +
					__("View full document") +
					"</a>" +
				"</div>"
			);
		}
		parts.push("</div>");
		return parts.join("");
	}

	function extractServerError(xhr, fallbackMsg) {
		var message = fallbackMsg || __("Unable to record consent. Please try again.");
		try {
			var body =
				(xhr && xhr.responseJSON) ||
				(xhr && xhr.responseText ? JSON.parse(xhr.responseText) : null);
			if (body && body._server_messages) {
				var parsed = JSON.parse(body._server_messages);
				if (Array.isArray(parsed) && parsed.length) {
					var first = JSON.parse(parsed[0]);
					if (first && first.message) {
						return first.message;
					}
				}
			}
			if (body && body.message) {
				return body.message;
			}
		} catch (e) {}
		return message;
	}

	function openModalWithDocuments(options, docsByType) {
		$("#" + MODAL_ID).remove();

		var requireCompletion = Boolean(options.requireCompletion);
		var channel = options.channel || "web_app";
		var state = {
			ageBand: options.ageBand === "18_plus" || options.ageBand === "under_18" ? options.ageBand : null,
			step: null,
			consentSessionId: options.consentSessionId || null,
			submitting: false,
			completed: false,
		};

		var missing = Array.isArray(options.missingConsentTypes) ? options.missingConsentTypes : [];
		function resolveInitialStep() {
			if (!state.ageBand) {
				return "age_band";
			}
			if (state.ageBand === "18_plus") {
				return "adult";
			}
			if (missing.length && missing.indexOf("guardian") === -1 && missing.indexOf("student_self") !== -1) {
				return "student";
			}
			return "guardian";
		}
		state.step = resolveInitialStep();

		var closeBtnHtml = requireCompletion
			? ""
			: '<button type="button" class="close" data-dismiss="modal" aria-label="Close"><span aria-hidden="true">&times;</span></button>';

		var $modal = $(
			'<div class="modal fade" id="' + MODAL_ID + '" tabindex="-1" role="dialog" aria-labelledby="' + MODAL_ID + '-title">' +
				'<div class="modal-dialog modal-dialog-centered modal-lg" role="document">' +
					'<div class="modal-content">' +
						'<div class="modal-header">' +
							'<h5 class="modal-title" id="' + MODAL_ID + '-title">' + __("Consent & Terms") + "</h5>" +
							closeBtnHtml +
						"</div>" +
						'<div class="modal-body"></div>' +
						'<div class="modal-footer justify-content-between"></div>' +
					"</div>" +
				"</div>" +
			"</div>"
		);

		$("body").append($modal);

		function showError(msg) {
			var $err = $modal.find(".consent-modal-error");
			if (!$err.length) {
				$err = $('<div class="alert alert-danger consent-modal-error mt-2 mb-0"></div>');
				$modal.find(".modal-body").append($err);
			}
			$err.text(msg).show();
		}

		function clearError() {
			$modal.find(".consent-modal-error").hide().text("");
		}

		function closeModal(completedPayload) {
			state.completed = true;
			$modal.modal("hide");
			setTimeout(function () {
				$modal.remove();
			}, 300);
			if (typeof options.onComplete === "function") {
				options.onComplete(completedPayload);
			}
		}

		function buildCaptureArgs(extra) {
			var args = {
				channel: channel,
				age_band: state.ageBand,
			};
			if (options.user) {
				args.user = options.user;
			}
			if (options.mobile) {
				args.mobile = options.mobile;
			}
			if (state.consentSessionId) {
				args.consent_session_id = state.consentSessionId;
			}
			Object.keys(extra || {}).forEach(function (k) {
				if (extra[k] !== undefined && extra[k] !== null && extra[k] !== "") {
					args[k] = extra[k];
				}
			});
			return args;
		}

		function submitConsent(args, onCaptured) {
			if (state.submitting) {
				return;
			}
			clearError();
			state.submitting = true;
			var $primary = $modal.find(".btn-consent-primary");
			var originalText = $primary.text();
			$primary.prop("disabled", true).text(__("Saving..."));

			frappe.call({
				type: "POST",
				method: "solve_ninja.api.consent.capture_user_consent",
				args: args,
				callback: function (r) {
					state.submitting = false;
					$primary.prop("disabled", false).text(originalText);
					var payload = (r && r.message) || {};
					if (payload.consent_session_id) {
						state.consentSessionId = payload.consent_session_id;
					}
					onCaptured(payload);
				},
				error: function (xhr) {
					state.submitting = false;
					$primary.prop("disabled", false).text(originalText);
					showError(extractServerError(xhr));
				},
			});
		}

		function renderStep() {
			var $body = $modal.find(".modal-body");
			var $footer = $modal.find(".modal-footer");
			$body.empty();
			$footer.empty();

			var skipBtn = requireCompletion
				? "<span></span>"
				: '<button type="button" class="btn btn-link text-muted btn-consent-skip">' + __("Skip for now") + "</button>";

			if (state.step === "age_band") {
				$modal.find(".modal-title").text(__("Confirm Your Age Group"));
				$body.html(
					"<p>" + __("Please confirm your age group to review the applicable consent terms.") + "</p>" +
					'<div class="form-group">' +
						'<div class="custom-control custom-radio mb-2">' +
							'<input type="radio" id="consent-age-18-plus" name="consent_age_band" value="18_plus" class="custom-control-input">' +
							'<label class="custom-control-label" for="consent-age-18-plus">' + __("I am 18 years or older") + "</label>" +
						"</div>" +
						'<div class="custom-control custom-radio">' +
							'<input type="radio" id="consent-age-under-18" name="consent_age_band" value="under_18" class="custom-control-input">' +
							'<label class="custom-control-label" for="consent-age-under-18">' + __("I am under 18 years old") + "</label>" +
						"</div>" +
					"</div>"
				);
				$footer.html(
					skipBtn +
					'<button type="button" class="btn btn-primary btn-consent-primary">' + __("Continue") + "</button>"
				);

				$footer.find(".btn-consent-primary").on("click", function () {
					var selected = $body.find('input[name="consent_age_band"]:checked').val();
					if (!selected) {
						showError(__("Please select your age group to continue."));
						return;
					}
					state.ageBand = selected;
					state.step = selected === "18_plus" ? "adult" : "guardian";
					renderStep();
				});
			} else if (state.step === "adult") {
				var adultDoc = docsByType.Adult;
				$modal.find(".modal-title").text(__("Adult User Consent"));
				$body.html(
					renderDocumentCard(adultDoc) +
					'<div class="custom-control custom-checkbox">' +
						'<input type="checkbox" class="custom-control-input" id="consent-adult-agree">' +
						'<label class="custom-control-label" for="consent-adult-agree">' +
							__("I confirm that I am 18 years or older and accept these consent terms.") +
						"</label>" +
					"</div>"
				);

				var backOrSkip = !options.ageBand
					? '<button type="button" class="btn btn-outline-secondary btn-consent-back">' + __("Back") + "</button>"
					: skipBtn;

				$footer.html(
					backOrSkip +
					'<button type="button" class="btn btn-primary btn-consent-primary">' + __("Accept & Continue") + "</button>"
				);

				$footer.find(".btn-consent-back").on("click", function () {
					state.ageBand = null;
					state.step = "age_band";
					renderStep();
				});

				$footer.find(".btn-consent-primary").on("click", function () {
					if (!$body.find("#consent-adult-agree").is(":checked")) {
						showError(__("Please check the consent confirmation box to continue."));
						return;
					}
					if (!adultDoc || !adultDoc.name) {
						showError(__("Active Adult consent document is unavailable."));
						return;
					}
					submitConsent(
						buildCaptureArgs({
							consent_type: "adult_self",
							document: adultDoc.name,
							document_type: "Adult",
						}),
						function (payload) {
							closeModal(payload);
						}
					);
				});
			} else if (state.step === "guardian") {
				var guardianDoc = docsByType.Guardian;
				$modal.find(".modal-title").text(__("Step 1 of 2: Parent / Guardian Consent"));
				$body.html(
					renderDocumentCard(guardianDoc) +
					'<div class="form-group">' +
						'<label for="consent-guardian-name">' + __("Parent / Guardian Full Name") + ' <span class="text-danger">*</span></label>' +
						'<input type="text" class="form-control" id="consent-guardian-name" placeholder="' + __("Enter guardian full name") + '">' +
					"</div>" +
					'<div class="form-group">' +
						'<label for="consent-guardian-relationship">' + __("Relationship (Optional)") + "</label>" +
						'<input type="text" class="form-control" id="consent-guardian-relationship" placeholder="' + __("e.g., Mother, Father, Legal Guardian") + '">' +
					"</div>" +
					'<div class="custom-control custom-checkbox">' +
						'<input type="checkbox" class="custom-control-input" id="consent-guardian-agree">' +
						'<label class="custom-control-label" for="consent-guardian-agree">' +
							__("I confirm that I am the parent or legal guardian and give consent for this minor.") +
						"</label>" +
					"</div>"
				);

				var guardianLeftBtn = !options.ageBand
					? '<button type="button" class="btn btn-outline-secondary btn-consent-back">' + __("Back") + "</button>"
					: skipBtn;

				$footer.html(
					guardianLeftBtn +
					'<button type="button" class="btn btn-primary btn-consent-primary">' + __("Save Guardian Consent & Next") + "</button>"
				);

				$footer.find(".btn-consent-back").on("click", function () {
					state.ageBand = null;
					state.step = "age_band";
					renderStep();
				});

				$footer.find(".btn-consent-primary").on("click", function () {
					var guardianName = ($body.find("#consent-guardian-name").val() || "").trim();
					var guardianRelationship = ($body.find("#consent-guardian-relationship").val() || "").trim();

					if (!guardianName) {
						showError(__("Parent / Guardian name is required."));
						$body.find("#consent-guardian-name").focus();
						return;
					}
					if (!$body.find("#consent-guardian-agree").is(":checked")) {
						showError(__("Please confirm guardian consent to proceed."));
						return;
					}
					if (!guardianDoc || !guardianDoc.name) {
						showError(__("Active Guardian consent document is unavailable."));
						return;
					}

					submitConsent(
						buildCaptureArgs({
							consent_type: "guardian",
							document: guardianDoc.name,
							document_type: "Guardian",
							guardian_name: guardianName,
							guardian_relationship: guardianRelationship,
						}),
						function () {
							state.step = "student";
							renderStep();
						}
					);
				});
			} else if (state.step === "student") {
				var studentDoc = docsByType.Student;
				$modal.find(".modal-title").text(__("Step 2 of 2: Student Consent"));
				$body.html(
					renderDocumentCard(studentDoc) +
					'<div class="custom-control custom-checkbox">' +
						'<input type="checkbox" class="custom-control-input" id="consent-student-agree">' +
						'<label class="custom-control-label" for="consent-student-agree">' +
							__("I have read and accept the student consent terms.") +
						"</label>" +
					"</div>"
				);
				$footer.html(
					skipBtn +
					'<button type="button" class="btn btn-primary btn-consent-primary">' + __("Accept & Finish") + "</button>"
				);

				$footer.find(".btn-consent-primary").on("click", function () {
					if (!$body.find("#consent-student-agree").is(":checked")) {
						showError(__("Please check the student consent confirmation box to finish."));
						return;
					}
					if (!studentDoc || !studentDoc.name) {
						showError(__("Active Student consent document is unavailable."));
						return;
					}
					submitConsent(
						buildCaptureArgs({
							consent_type: "student_self",
							document: studentDoc.name,
							document_type: "Student",
						}),
						function (payload) {
							closeModal(payload);
						}
					);
				});
			}

			$footer.find(".btn-consent-skip").on("click", function () {
				$modal.modal("hide");
			});
		}

		$modal.on("hidden.bs.modal", function () {
			$modal.remove();
			if (!state.completed && typeof options.onSkip === "function") {
				options.onSkip();
			}
		});

		renderStep();
		$modal.modal({
			backdrop: requireCompletion ? "static" : true,
			keyboard: !requireCompletion,
			show: true,
		});
	}

	window.SolveNinjaConsent = {
		open: function (options) {
			var opts = options || {};
			fetchActiveDocuments(
				function (docsByType) {
					openModalWithDocuments(opts, docsByType);
				},
				function () {
					if (opts.requireCompletion) {
						frappe.msgprint({
							title: __("Consent Unavailable"),
							message: __("Active consent documents could not be loaded. Please try again or contact support."),
							indicator: "red",
						});
						return;
					}
					if (typeof opts.onSkip === "function") {
						opts.onSkip();
					} else if (typeof opts.onComplete === "function") {
						opts.onComplete(null);
					}
				}
			);
		},
	};
})();
