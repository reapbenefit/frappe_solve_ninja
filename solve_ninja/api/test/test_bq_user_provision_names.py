from frappe.tests import UnitTestCase

from solve_ninja.api.glific_sync import _first_name_from_bq_row, _user_data_from_bq_row


class TestBqUserProvisionNames(UnitTestCase):
	def test_prefers_preferred_name(self):
		row = {
			"preferred_name": "Asha",
			"field_name": "Flow Name",
			"contact_name": "WhatsApp Name",
		}
		self.assertEqual(_first_name_from_bq_row(row), "Asha")

	def test_uses_flow_name_when_preferred_missing(self):
		row = {
			"preferred_name": "",
			"field_name": "Flow Name",
			"contact_name": "WhatsApp Name",
		}
		self.assertEqual(_first_name_from_bq_row(row), "Flow Name")

	def test_uses_whatsapp_name_when_other_names_missing(self):
		row = {
			"preferred_name": None,
			"field_name": "  ",
			"contact_name": "WhatsApp Name",
		}
		self.assertEqual(_first_name_from_bq_row(row), "WhatsApp Name")

	def test_skips_phone_names_and_falls_back_to_solve_ninja(self):
		row = {
			"preferred_name": "919876543210",
			"field_name": "",
			"contact_name": "9876543210",
		}
		self.assertEqual(_first_name_from_bq_row(row), "Solve Ninja")

	def test_user_data_does_not_use_mobile_as_name(self):
		data = _user_data_from_bq_row({"whatsapp_id": 12}, "919876543210")
		self.assertEqual(data["first_name"], "Solve Ninja")
		self.assertEqual(data["mobile"], "919876543210")
