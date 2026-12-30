# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import get_url_to_form
from solve_ninja.utils import find_or_create_user_by_mobile, validate_and_normalize_mobile
from frappe.model.workflow import apply_workflow


class MentorshipRequest(Document):
	def validate(self):
		self.update_mentor_details()
		self.update_mentee_details()
		# self.send_feedback_to_mentor()
		# self.send_feedback_to_mentee()

	def before_save(self):
		self.set_public_view_token()

	def set_public_view_token(self):
		"""The mentor opens the request with a secret link, which works only while a mentor is assigned."""
		self.public_view_enabled = 1 if self.assigned_mentor else 0
		if self.assigned_mentor and not self.public_view_token:
			self.public_view_token = frappe.generate_hash(length=24)

	def update_mentee_details(self):
		"""
		Update the mentee details based on the mentee user.
		"""
		if self.phone and not self.mentee_user:
			user_doc = find_or_create_user_by_mobile(self.phone, self.mentee or self.phone)
			self.mentee_user = (user_doc or {}).get("user")

	def update_mentor_details(self):
		"""
		Update the mentor details based on the mentor expertise.
		"""
		if self.assigned_mentor:
			self.mentor_name = frappe.get_value("User", self.assigned_mentor, "full_name")
	
	# def send_feedback_to_mentor(self):

	def on_update(self):
		"""
		Send notification to mentor when assigned_mentor field changes
		Log workflow state changes as comments
		"""
		# Check if assigned_mentor has changed
		doc_before_save = self.get_doc_before_save()
		if doc_before_save:
			old_mentor = doc_before_save.get("assigned_mentor")
			new_mentor = self.get("assigned_mentor")
			
			# Only send notification if mentor was assigned (changed from None/empty to a value)
			# or if mentor was changed to a different mentor
			if new_mentor and new_mentor != old_mentor:
				try:
					self.send_mentorship_assignment_notification()
				except Exception as e:
					# Log error but don't prevent document save
					frappe.log_error(message=f"Error sending mentorship assignment notification: {str(e)}", title="Mentorship Assignment Notification Error")
			
			# Log workflow state changes
			old_state = doc_before_save.get("workflow_state")
			new_state = self.get("workflow_state")
			
			if old_state != new_state:
				# State has changed - log it as a comment
				if new_state:
					comment_text = f"Workflow state changed: {old_state or 'None'} → {new_state}"
				else:
					comment_text = f"Workflow state changed: {old_state} → None"
				
				try:
					self.add_comment("Comment", comment_text)
				except Exception as e:
					# Log error but don't prevent document save
					frappe.log_error(message=f"Error adding workflow state comment: {str(e)}", title="Workflow State Comment Error")
				
				# Send HSM notification if state changed to "Invalid Request"
				if new_state and new_state == "Invalid Request":
					try:
						self.send_invalid_request_notification_to_mentee()
					except Exception as e:
						# Log error but don't prevent document save
						frappe.log_error(message=f"Error sending invalid request notification to mentee: {str(e)}", title="Invalid Request Notification Error")

		self.auto_assign_mentor()
	
	def send_mentorship_assignment_notification(self):
		"""
		Send WhatsApp notification to mentor when assigned to a mentorship request
		Follows the same pattern as send_hsm_otp for wa_id handling
		"""
		# Get Solve Ninja Settings
		solve_ninja_settings = frappe.get_single("Solve Ninja Settings")
		
		# Check if Glific is enabled and mentor request template ID is configured
		if solve_ninja_settings.channel != "Glific" or not solve_ninja_settings.mentor_request_template_id:
			frappe.log_error("Glific not enabled or mentor request template ID not configured")
			self.add_comment("Comment", "Mentorship assignment notification failed: Glific not enabled or template ID not configured")
			return False
		
		assigned_mentor = self.get("assigned_mentor")
		if not assigned_mentor:
			frappe.log_error("No assigned mentor found in mentorship request")
			self.add_comment("Comment", "Mentorship assignment notification failed: No assigned mentor found")
			return False
		
		# Get Glific Settings
		glific_settings = frappe.get_doc("Glific Settings")
		
		# Get ninja profile - name matches assigned_mentor value
		if not frappe.db.exists("Ninja Profile", assigned_mentor):
			frappe.log_error(f"Ninja Profile not found for assigned_mentor: {assigned_mentor}")
			self.add_comment("Comment", f"Mentorship assignment notification failed: Ninja Profile not found for mentor {assigned_mentor}")
			return False
		
		ninja_profile = frappe.get_doc("Ninja Profile", assigned_mentor, for_update=False)
		
		# Get contact ID - same pattern as send_hsm_otp
		contact_id = None
		
		if not ninja_profile.wa_id:
			# Get User Metadata to get User, then get mobile number
			if not frappe.db.exists("User Metadata", assigned_mentor):
				frappe.log_error(f"User Metadata not found for assigned_mentor: {assigned_mentor}")
				self.add_comment("Comment", f"Mentorship assignment notification failed: User Metadata not found for mentor {assigned_mentor}")
				return False
			
			user_metadata = frappe.get_doc("User Metadata", assigned_mentor)
			user_name = user_metadata.user
			
			# Get User's mobile number
			user = frappe.get_doc("User", user_name)
			if not user.mobile_no:
				frappe.log_error(f"User {user_name} does not have mobile number")
				self.add_comment("Comment", f"Mentorship assignment notification failed: User {user_name} does not have mobile number")
				return False
			
			# Get contact by phone if wa_id not stored
			mobile_no = validate_and_normalize_mobile(user.mobile_no)
			response = glific_settings.get_contact_by_phone(mobile_no)
			contact_id = (
				response
				.get('data', {})
				.get('contactByPhone', {})
				.get('contact', {})
				.get('id')
			)
			if contact_id:
				# Store wa_id in ninja profile for future use
				ninja_profile.db_set("wa_id", contact_id, commit=False)
				ninja_profile.reload()
		else:
			# Use existing wa_id
			contact_id = ninja_profile.wa_id
		
		if not contact_id:
			frappe.log_error(f"Failed to get Glific contact for mentor {assigned_mentor}")
			self.add_comment("Comment", f"Mentorship assignment notification failed: Failed to get Glific contact for mentor {assigned_mentor}")
			return False
		
		# Prepare template parameters with mentorship request details
		# Template structure:
		# {{1}} mentee
		# {{2}} phone
		# {{3}} discovered_problem
		# {{4}} why_personal
		# {{6}} url to mentorship_request
		# Build URL with public view token
		if self.public_view_token:
			base_url = frappe.utils.get_url()
			mentorship_url = f"{base_url}/mentorship-request?token={self.public_view_token}"
		else:
			# Fallback to regular form URL if token not available
			mentorship_url = get_url_to_form("Mentorship Request", self.name)
		
		parameters = [
			self.mentee or "N/A",  # {{1}} Mentee name
			self.phone or "N/A",  # {{2}} Phone
			self.discovered_problem or "N/A",  # {{3}} Discovered problem
			self.why_personal or "N/A",  # {{4}} Why personal
			mentorship_url  # {{6}} URL to mentorship request
		]
		
		# Send HSM message using the existing method
		response = glific_settings.send_hsm_message(contact_id, solve_ninja_settings.mentor_request_template_id, parameters)
		
		# Check if message was sent successfully
		if response and response.get("data") and response["data"].get("sendHsmMessage"):
			message_data = response["data"]["sendHsmMessage"]
			if message_data.get("message") and not message_data.get("errors"):
				self.add_comment("Comment", f"Mentorship assignment notification sent successfully to mentor {self.mentor_name}")
				
			else:
				error_details = str(message_data.get('errors', 'Unknown error'))
				frappe.log_error(f"HSM send failed for mentorship assignment", message_data.get('errors'))
				self.add_comment("Comment", f"Mentorship assignment notification failed: HSM send error - {error_details}")
				
		else:
			# Handle specific error cases
			if response and response.get("errors"):
				error_messages = [error.get("message", "Unknown error") for error in response["errors"]]
				error_text = "; ".join(error_messages)
				frappe.log_error(f"HSM send failed for mentorship assignment to {self.mentor_name}: {error_text}")
				self.add_comment("Comment", f"Mentorship assignment notification failed: {error_text}")
			else:
				frappe.log_error(f"Invalid HSM response for mentorship assignment", response)
				self.add_comment("Comment", "Mentorship assignment notification failed: Invalid HSM response")
		
		# Send notification to mentee
		# Check if mentee phone is available
		if not self.phone:
			frappe.log_error("No phone number found for mentee")
			self.add_comment("Comment", "Mentorship assignment notification to mentee skipped: No phone number found")
			return False
		
		# Get mentee contact ID - same pattern as mentor
		mentee_contact_id = None
		
		# First, try to use mentee_whatsapp_id if available
		if self.mentee_whatsapp_id:
			mentee_contact_id = self.mentee_whatsapp_id
		else:
			# Get contact by phone if wa_id not stored
			mobile_no = validate_and_normalize_mobile(self.phone)
			response = glific_settings.get_contact_by_phone(mobile_no)
			mentee_contact_id = (
				response
				.get('data', {})
				.get('contactByPhone', {})
				.get('contact', {})
				.get('id')
			)
			
			# If we got contact_id, store it in mentee_whatsapp_id for future use
			if mentee_contact_id:
				self.db_set("mentee_whatsapp_id", mentee_contact_id, commit=False)
		
		if not mentee_contact_id:
			frappe.log_error(f"Failed to get Glific contact for mentee {self.mentee} with phone {self.phone}")
			self.add_comment("Comment", f"Mentorship assignment notification to mentee failed: Failed to get Glific contact")
			return False
		
		# Send HSM message to mentee
		response = glific_settings.send_hsm_message(mentee_contact_id, solve_ninja_settings.mentor_assignment_notification_template, [])
		# Check if message was sent successfully
		if response and response.get("data") and response["data"].get("sendHsmMessage"):
			message_data = response["data"]["sendHsmMessage"]
			if message_data.get("message") and not message_data.get("errors"):
				self.add_comment("Comment", f"Mentorship assignment notification to the mentee sent successfully - {self.mentee}")
				return True
			else:
				error_details = str(message_data.get('errors', 'Unknown error'))
				frappe.log_error(f"HSM send failed for mentorship assignment to mentee - {self.mentee}", message_data.get('errors'))
				self.add_comment("Comment", f"Mentorship assignment notification to mentee failed: HSM send error - {error_details}")
				return False
		else:
			# Handle specific error cases
			if response and response.get("errors"):
				error_messages = [error.get("message", "Unknown error") for error in response["errors"]]
				error_text = "; ".join(error_messages)
				frappe.log_error(f"HSM send failed for mentorship assignment to mentee - {self.mentee}: {error_text}")
				self.add_comment("Comment", f"Mentorship assignment notification to mentee failed: {error_text}")
			else:
				frappe.log_error(f"Invalid HSM response for mentorship assignment to mentee", response)
				self.add_comment("Comment", "Mentorship assignment notification to mentee failed: Invalid HSM response")
			return False
	
	def send_invalid_request_notification_to_mentee(self):
		"""
		Send WhatsApp notification to mentee when mentorship request status is changed to Invalid Request
		"""
		# Get Solve Ninja Settings
		solve_ninja_settings = frappe.get_single("Solve Ninja Settings")
		
		# Check if Glific is enabled and template ID is configured
		# Using mentor_assignment_notification_template for now - you may want to add a specific field like mentee_invalid_request_template
		if solve_ninja_settings.channel != "Glific" or not solve_ninja_settings.mentor_assignment_notification_template:
			frappe.log_error("Glific not enabled or notification template ID not configured")
			self.add_comment("Comment", "Invalid request notification failed: Glific not enabled or template ID not configured")
			return False
		
		# Check if mentee phone is available
		if not self.phone:
			frappe.log_error("No phone number found for mentee")
			self.add_comment("Comment", "Invalid request notification failed: No phone number found for mentee")
			return False
		
		# Get Glific Settings
		glific_settings = frappe.get_doc("Glific Settings")
		
		# Get mentee contact ID
		contact_id = None
		
		# First, try to use mentee_whatsapp_id if available
		if self.mentee_whatsapp_id:
			contact_id = self.mentee_whatsapp_id
		else:
			# Get contact by phone if wa_id not stored
			mobile_no = validate_and_normalize_mobile(self.phone)
			response = glific_settings.get_contact_by_phone(mobile_no)
			contact_id = (
				response
				.get('data', {})
				.get('contactByPhone', {})
				.get('contact', {})
				.get('id')
			)
			
			# If we got contact_id, store it in mentee_whatsapp_id for future use
			if contact_id:
				self.db_set("mentee_whatsapp_id", contact_id, commit=False)
		
		if not contact_id:
			frappe.log_error(f"Failed to get Glific contact for mentee {self.mentee} with phone {self.phone}")
			self.add_comment("Comment", f"Invalid request notification failed: Failed to get Glific contact for mentee")
			return False
		
		# Send HSM message - using empty parameters list as you mentioned no parameters needed
		# Note: If your template requires parameters, you'll need to add them here
		response = glific_settings.send_hsm_message(contact_id, solve_ninja_settings.invalid_request_notification_template, [])
		
		# Check if message was sent successfully
		if response and response.get("data") and response["data"].get("sendHsmMessage"):
			message_data = response["data"]["sendHsmMessage"]
			if message_data.get("message") and not message_data.get("errors"):
				self.add_comment("Comment", f"Invalid request notification sent successfully to mentee {self.mentee}")
				return True
			else:
				error_details = str(message_data.get('errors', 'Unknown error'))
				frappe.log_error(f"HSM send failed for invalid request notification to mentee - {self.mentee}", message_data.get('errors'))
				self.add_comment("Comment", f"Invalid request notification failed: HSM send error - {error_details}")
				return False
		else:
			# Handle specific error cases
			if response and response.get("errors"):
				error_messages = [error.get("message", "Unknown error") for error in response["errors"]]
				error_text = "; ".join(error_messages)
				frappe.log_error(f"HSM send failed for invalid request notification to mentee - {self.mentee}: {error_text}")
				self.add_comment("Comment", f"Invalid request notification failed: {error_text}")
			else:
				frappe.log_error(f"Invalid HSM response for invalid request notification to mentee", response)
				self.add_comment("Comment", "Invalid request notification failed: Invalid HSM response")
			return False
	
	def auto_assign_mentor(self):
		if (
			self.workflow_state == "Valid Request"
			and self.assigned_mentor
		):
			frappe.db.commit()
			apply_workflow(self, "Assign Mentor")

def get_permission_query_conditions(user):
	"""
	Get permission query conditions for Mentorship Request
	"""
	roles = frappe.get_roles(user)
	
	# Allow full access for Administrator, System Manager, and Mentorship Manager
	if any(role in roles for role in ["Administrator", "System Manager", "Mentorship Manager"]):
		return None
	
	return """(`tabMentorship Request`.assigned_mentor = '{0}')""".format(user)
	
def has_permission(doc, user):
	"""
	Check if user has permission to read Mentorship Request
	"""
	roles = frappe.get_roles(user)
	
	# Allow full access for Administrator, System Manager, and Mentorship Manager
	if any(role in roles for role in ["Administrator", "System Manager", "Mentorship Manager"]):
		return True
	
	return doc.assigned_mentor == user