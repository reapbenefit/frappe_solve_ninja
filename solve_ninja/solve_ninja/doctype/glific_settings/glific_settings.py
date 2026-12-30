# Copyright (c) 2025, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
import requests
import json
import time
import random
from psycopg2.errors import SerializationFailure

from solve_ninja.access import limit_calls

DEFAULT_GRAPHQL_TIMEOUT = 15
WA_MAYTAPI_SYNC_TIMEOUT = 180
DELETE_GROUP_TIMEOUT = 3600
LOGIN_MFA_CACHE_KEY = "glific_settings:login_mfa_required"
OTP_RESEND_CACHE_KEY = "glific_settings:otp_resend"
OTP_VERIFY_LIMIT_NAME = "glific_otp_verify"
OTP_RESEND_SECONDS = 30
OTP_VERIFY_LIMIT = 10
OTP_VERIFY_WINDOW = 10 * 60
LOGIN_MFA_FLAG_SECONDS = 15 * 60
MFA_REAUTH_MESSAGE = "Glific session expired. Open Glific Settings and Connect with the OTP."

logger = frappe.logger("api", allow_site=True, file_count=50)
logger.setLevel("DEBUG")


def _glific_error_message(response):
    """Return Glific's error text without including tokens or secrets."""
    try:
        body = response.json()
    except ValueError:
        text = (response.text or "").strip()
        return text or None

    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if isinstance(error, dict):
        return error.get("message") or None
    if isinstance(error, str):
        return error
    return None


class GlificSettings(Document):
    def connect_to_glific(self):
        """Start Glific staff login. Tokens are saved only when Glific returns them."""
        self._validate_connection_fields()
        try:
            result = self._get_glific_session()
        except Exception as e:
            frappe.throw(f"Failed to connect to Glific: {str(e)}")

        if result.get("mfa_required"):
            self._mark_otp_sent()
            return {
                "success": False,
                "mfa_required": True,
                "sent_to": result.get("sent_to") or [],
                "msg": "Enter the Glific login code to finish connecting.",
            }
        if result.get("success"):
            return result
        frappe.throw(result.get("msg") or "Failed to connect to Glific.")

    def verify_glific_otp(self, otp):
        """Complete Glific staff login with the one-time code."""
        self._validate_connection_fields()
        otp = str(otp or "").strip()
        if not otp.isdigit() or len(otp) != 6:
            frappe.throw("Please enter a valid 6-digit OTP.")

        limit_calls(OTP_VERIFY_LIMIT_NAME, "glific_settings", OTP_VERIFY_LIMIT, OTP_VERIFY_WINDOW)
        result = self._get_glific_session(otp=otp)
        if result.get("success"):
            return result
        if result.get("mfa_required"):
            frappe.throw("Glific still requires a login code. Request a new code and try again.")
        return result

    def resend_glific_otp(self):
        """Ask Glific to send a new staff login code."""
        self._validate_connection_fields()
        self._enforce_otp_resend_cooldown()
        result = self._get_glific_session()
        if result.get("success"):
            return result
        if result.get("mfa_required"):
            self._mark_otp_sent()
            return {
                "success": False,
                "mfa_required": True,
                "sent_to": result.get("sent_to") or [],
                "msg": "A new Glific login code was sent.",
            }
        frappe.throw(result.get("msg") or "Failed to resend the Glific login code.")

    def refresh_access_token(self):
        """Refresh Glific access token."""
        self._validate_token_fields()
        try:
            return self._refresh_token()
        except Exception as e:
            frappe.throw(f"Failed to refresh token: {str(e)}")


    def _validate_connection_fields(self):
        if not self.phone or not self.get_password() or not self.api_url:
            frappe.throw("Glific Phone, Password, and API URL are required to connect.")

    def _validate_token_fields(self):
        if not self.api_url or not self.access_token or not self.renewal_token:
            frappe.throw("API URL, access token, and renewal token are required.")

    def _make_api_url(self, endpoint):
        base = self.api_url.rstrip("/")
        return f"{base}{endpoint}"

    def _get_headers(self, token=None):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json"
        }
        if token:
            headers["Authorization"] = f"{token}"
        return headers

    def _post(self, url, payload, headers, timeout=DEFAULT_GRAPHQL_TIMEOUT, context=None):
        try:
            response = requests.post(url, json=payload, headers=headers, timeout=timeout)
            glific_message = _glific_error_message(response)
            if response.status_code == 401:
                log_detail = glific_message or "Unauthorized"
                frappe.log_error(f"Glific 401 Unauthorized: {log_detail}", f"Glific API Error ({url})")
                error = (
                    glific_message
                    if context == "login" and glific_message
                    else "Unauthorized (401): Invalid credentials or token. Please re-authenticate."
                )
                return {"error": error, "message": glific_message, "status_code": 401}
            if response.status_code == 403:
                log_detail = glific_message or "Forbidden"
                frappe.log_error(f"Glific 403 Forbidden: {log_detail}", f"Glific API Error ({url})")
                error = (
                    glific_message
                    if context == "login" and glific_message
                    else "Forbidden (403): Access denied. Please check your permissions."
                )
                return {"error": error, "message": glific_message, "status_code": 403}
            if response.status_code in (400, 429):
                log_detail = glific_message or f"HTTP {response.status_code}"
                frappe.log_error(
                    f"Glific {response.status_code}: {log_detail}",
                    f"Glific API Error ({url})",
                )
                return {
                    "error": glific_message or f"Glific request failed ({response.status_code}).",
                    "message": glific_message,
                    "status_code": response.status_code,
                }
            response.raise_for_status()
            return response.json()
        except requests.Timeout:
            frappe.log_error(frappe.get_traceback(), f"Glific API Timeout ({url})")
            if context == "delete":
                friendly = (
                    f"Glific collection delete timed out after {timeout}s. "
                    "The delete job will retry when Glific is responsive."
                )
            elif context == "wa_sync":
                friendly = (
                    f"Glific API timed out after {timeout}s. "
                    "For WhatsApp group refresh, try again or use Refresh from WhatsApp when Glific/Maytapi is responsive."
                )
            else:
                friendly = f"Glific API timed out after {timeout}s. Please try again later."
            return {"error": friendly}
        except requests.RequestException as e:
            frappe.log_error(frappe.get_traceback(), f"Glific API Error ({url})")
            return {"error": str(e)}

    def _save_tokens(self, data):
        lock_name = "glific_settings:token_update"
        lock_timeout = 30
        def _attempt_save():
            fresh = frappe.get_doc("Glific Settings")
            fresh.access_token = data["access_token"]
            fresh.renewal_token = data["renewal_token"]
            fresh.token_expiry_time = data["token_expiry_time"]
            fresh.last_login_time = data.get("last_login_time")
            fresh.save(ignore_permissions=True)
            # Update in-memory doc so retries use the new token (fixes "Authentication failed after retries")
            self.access_token = data["access_token"]
            self.renewal_token = data["renewal_token"]
            self.token_expiry_time = data.get("token_expiry_time")
            self.last_login_time = data.get("last_login_time")
            self._clear_login_mfa_required()

        lock = None
        try:
            lock = frappe.cache().lock(lock_name, timeout=lock_timeout)
        except Exception:
            pass

        if lock:
            with lock:
                self._save_with_retry(_attempt_save)
        else:
            self._save_with_retry(_attempt_save)

        # Ensure current instance uses the latest tokens for immediate retries
        self.access_token = data.get("access_token")
        self.renewal_token = data.get("renewal_token")
        self.token_expiry_time = data.get("token_expiry_time")
        self.last_login_time = data.get("last_login_time")
        self._clear_login_mfa_required()

    def _save_with_retry(self, fn, attempts=5):
        for i in range(attempts):
            try:
                fn()
                return
            except SerializationFailure:
                frappe.db.rollback()
                # small jitter to avoid thundering herd
                time.sleep(0.1 + random.random() * 0.3)
            except Exception:
                # if it's something else, don't mask it
                raise

        frappe.throw("Failed to save Glific tokens due to repeated concurrent updates. Please retry.")

    def _api_post_with_reauth(self, endpoint, payload, headers=None, retry=True):
        """
        Makes a POST request. If 401, tries to refresh token, then retry.
        If still 401, tries password login only when Glific returns tokens immediately.
        If Glific asks for OTP, stop instead of sending more staff codes.
        """
        url = self._make_api_url(endpoint)
        if headers is None:
            headers = self._get_headers(token=self.access_token)
        response_data = self._post(url, payload, headers)

        if response_data.get("status_code") == 401 and retry:
            if self._recover_glific_auth():
                headers = self._get_headers(token=self.access_token)
                response_data = self._post(url, payload, headers)
                if response_data.get("status_code") != 401:
                    return response_data

            frappe.throw("Authentication failed with Glific after retries (refresh & re-login). Please check credentials or renewal token.")

        return response_data

    def _recover_glific_auth(self):
        """Renew the session, then try one password login if Glific does not require OTP."""
        refresh_result = self._refresh_token()
        if refresh_result.get("success"):
            return True

        if self._login_mfa_required():
            frappe.throw(MFA_REAUTH_MESSAGE)

        login_result = self._get_glific_session()
        if login_result.get("success"):
            return True
        if login_result.get("mfa_required"):
            self._mark_login_mfa_required()
            frappe.throw(MFA_REAUTH_MESSAGE)
        return False

    def _session_payload(self, otp=None):
        user = {
            "phone": self.phone,
            "password": self.get_password(),
        }
        if otp:
            user["otp"] = otp
        return {"user": user}

    def _get_glific_session(self, otp=None):
        """Login with phone and password, plus OTP when Glific requires it."""
        url = self._make_api_url("/api/v1/session")
        headers = self._get_headers()
        response_data = self._post(url, self._session_payload(otp), headers, context="login")
        status_code = response_data.get("status_code")
        glific_message = response_data.get("message") or response_data.get("error")

        if status_code == 401:
            frappe.throw(glific_message or "Invalid phone or password.")
        if status_code == 403:
            frappe.throw(glific_message or "Glific organization is suspended or paused.")
        if status_code == 400:
            return {
                "success": False,
                "msg": glific_message or "The code is wrong or has expired.",
            }
        if status_code == 429:
            frappe.throw(glific_message or "Too many Glific login attempts. Please try again later.")

        data = (response_data or {}).get("data") or {}
        if data.get("access_token"):
            self._save_tokens(data)
            return {"success": True, "msg": "Connected to Glific"}
        if data.get("mfa_required"):
            sent_to = data.get("sent_to") or []
            if not isinstance(sent_to, list):
                sent_to = [sent_to]
            return {
                "success": False,
                "mfa_required": True,
                "sent_to": sent_to,
                "msg": "Glific sent a login code.",
            }
        return {"success": False, "msg": "Glific login did not return a session."}

    def _refresh_token(self):
        """Refresh tokens using renewal token."""
        url = self._make_api_url("/api/v1/session/renew")
        headers = self._get_headers(token=self.renewal_token)
        payload = {
            "access_token": self.access_token,
            "renewal_token": self.renewal_token
        }
        response_data = self._post(url, payload, headers)
        if response_data.get("status_code") == 401:
            return {"success": False, "msg": "401 during token refresh"}
        if response_data.get("status_code") == 403:
            return {"success": False, "msg": "403 during token refresh"}

        data = (response_data or {}).get("data")
        if data and data.get("access_token"):
            self._save_tokens(data)
            return {"success": True, "msg": "Token refreshed"}
        return {"success": False, "msg": "Token refresh did not return a session."}

    def _login_mfa_required(self):
        return bool(frappe.cache().get_value(LOGIN_MFA_CACHE_KEY))

    def _mark_login_mfa_required(self):
        frappe.cache().set_value(LOGIN_MFA_CACHE_KEY, 1, expires_in_sec=LOGIN_MFA_FLAG_SECONDS)

    def _clear_login_mfa_required(self):
        frappe.cache().delete_value(LOGIN_MFA_CACHE_KEY)

    def _mark_otp_sent(self):
        frappe.cache().set_value(OTP_RESEND_CACHE_KEY, 1, expires_in_sec=OTP_RESEND_SECONDS)

    def _enforce_otp_resend_cooldown(self):
        if frappe.cache().get_value(OTP_RESEND_CACHE_KEY):
            frappe.throw("Please wait 30 seconds before asking for another code.")


    def call_some_protected_api(self, custom_payload):
        """
        Example method: use this pattern for all API calls needing authentication.
        This method will retry if token is expired/invalid.
        """
        endpoint = "/api/v1/some_protected_resource"
        return self._api_post_with_reauth(endpoint, custom_payload)
    
    def send_hsm_message(self, receiver_id, template_id, parameters=None):
        payload = {
            "query": """
                mutation sendHsmMessage($templateId: ID!, $receiverId: ID!, $parameters: [String]) {
                    sendHsmMessage(templateId: $templateId, receiverId: $receiverId, parameters: $parameters) {
                        message {
                            id
                            body
                            isHsm
                        }
                        errors {
                            key
                            message
                        }
                    }
                }
            """,
            "variables": {
                "templateId": int(template_id),
                "receiverId": int(receiver_id),
                "parameters": parameters or []
            }
        }
        return self._api_graphql_post_with_reauth(payload)

    def create_contact(self, phone, name=None):
        """
        Create a new contact in Glific
        """
        payload = {
            "query": """
                mutation createContact($input: ContactInput!) {
                    createContact(input: $input) {
                        contact {
                            id
                            name
                            phone
                        }
                        errors {
                            key
                            message
                        }
                    }
                }
            """,
            "variables": {
                "input": {
                    "phone": phone,
                    "name": name or f"User {phone}"
                }
            }
        }
        return self._api_graphql_post_with_reauth(payload)

    def send_whatsapp_message(self, receiver_id, message):
        """
        Send a regular WhatsApp message (not HSM template)
        """
        payload = {
            "query": """
                mutation sendMessage($receiverId: ID!, $message: String!) {
                    sendMessage(receiverId: $receiverId, message: $message) {
                        message {
                            id
                            body
                            isHsm
                        }
                        errors {
                            key
                            message
                        }
                    }
                }
            """,
            "variables": {
                "receiverId": int(receiver_id),
                "message": message
            }
        }
        return self._api_graphql_post_with_reauth(payload)

    def resume_glific_flow(self,flow_id,contact_id,result):
        #logger.info(f"Resuming Glific flow with flow_id: {flow_id}, contact_id: {contact_id}, result: {result}")
        payload = {
                "query": """
                    mutation resumeContactFlow($flowId: ID!, $contactId: ID!, $result: Json!) {
                        resumeContactFlow(flowId: $flowId, contactId: $contactId, result: $result) {
                            success
                            errors {
                                key
                                message
                            }
                        }
                    }
                """,
                "variables": {
                    "flowId": flow_id,
                    "contactId": contact_id,
                    "result": json.dumps({"result":result})
                }
        }
        logger.info(f"Resuming Glific flow with payload: {json.dumps(payload)}")
        return self._api_graphql_post_with_reauth(payload)
    
    def get_session_templates(self):
        payload = {
            "query": """
                query getSessionTemplates {
                    sessionTemplates {
                        id
                        label
                        body
                        status
                    }
                }
            """
        }
        return self._api_graphql_post_with_reauth(payload)

    def get_contact(self, contact_id):
        payload = {
            "query": """
                query getContact($id: ID!) {
                    contact(id: $id) {
                        contact {
                            id
                            name
                            phone
                            status
                        }
                    }
                }
            """,
            "variables": {
                "id": int(contact_id)
            }
        }
        return self._api_graphql_post_with_reauth(payload)

    def get_contact_by_phone(self, phone):
        """
        Fetch contact details from Glific using phone number.

        Args:
            phone (str): Phone number in international format (e.g., '919876543210')

        Returns:
            dict: Contact details from Glific
        """
        if not phone:
            frappe.throw("Phone number is required")

        payload = {
            "query": """
                query contactByPhone($phone: String!) {
                contactByPhone(phone: $phone) {
                    contact {
                    id
                    name
                    optinTime
                    optoutTime
                    phone
                    bspStatus
                    status
                    lastMessageAt
                    fields
                    settings
                    }
                }
                }
            """,
            "variables": {
                "phone": phone
            }
        }

        return self._api_graphql_post_with_reauth(payload)

    def get_flow(self, flow_id):
        """
        Fetch flow details from Glific using flow ID.

        Args:
            flow_id (int or str): Flow ID

        Returns:
            dict: Flow details from Glific including id, name, and keywords
        """
        if not flow_id:
            frappe.throw("Flow ID is required")

        payload = {
            "query": """
                query flow($id: ID!) {
                    flow(id: $id) {
                        flow {
                            id
                            name
                            keywords
                        }
                    }
                }
            """,
            "variables": {
                "id": int(flow_id) if isinstance(flow_id, str) else flow_id
            }
        }
        return self._api_graphql_post_with_reauth(payload)

    def update_flow(self, flow_id, name=None, keywords=None, remove_keywords=None):
        """
        Update flow in Glific. Adds or removes keywords from existing keywords list.
        If name is not provided, preserves existing flow name.

        Args:
            flow_id (int or str): Flow ID
            name (str, optional): Flow name. If None, uses existing name.
            keywords (list, optional): Keywords to add to existing keywords list.
            remove_keywords (list, optional): Keywords to remove from existing keywords list.

        Returns:
            dict: Updated flow details from Glific
        """
        if not flow_id:
            frappe.throw("Flow ID is required")

        # First, get existing flow data
        existing_flow_response = self.get_flow(flow_id)
        
        # Extract existing flow data
        existing_flow = None
        if existing_flow_response and "data" in existing_flow_response:
            existing_flow = existing_flow_response.get("data", {}).get("flow", {}).get("flow")
        
        if not existing_flow:
            frappe.throw(f"Flow with ID {flow_id} not found")

        # Use existing name if name not provided
        flow_name = name if name is not None else existing_flow.get("name", "")
        
        # Start with existing keywords (Glific stores keywords in lowercase)
        existing_keywords = existing_flow.get("keywords") or []
        if not isinstance(existing_keywords, list):
            existing_keywords = []
        
        # Normalize existing keywords to lowercase for comparison
        existing_keywords_lower = [kw.lower() if isinstance(kw, str) else kw for kw in existing_keywords]
        
        # Remove keywords first if specified
        if remove_keywords:
            if not isinstance(remove_keywords, list):
                remove_keywords = [remove_keywords]
            # Convert remove_keywords to lowercase for comparison
            remove_keywords_lower = [kw.lower() if isinstance(kw, str) else kw for kw in remove_keywords]
            # Build new list excluding keywords to remove (case-insensitive)
            merged_keywords = []
            for i, existing_kw in enumerate(existing_keywords):
                existing_kw_lower = existing_keywords_lower[i]
                if existing_kw_lower not in remove_keywords_lower:
                    merged_keywords.append(existing_kw)
        else:
            merged_keywords = list(existing_keywords)  # Keep original format from Glific
        
        # Add new keywords if specified (convert to lowercase for Glific)
        if keywords:
            if not isinstance(keywords, list):
                keywords = [keywords]
            # Convert merged_keywords to lowercase list for comparison
            merged_keywords_lower = [kw.lower() if isinstance(kw, str) else kw for kw in merged_keywords]
            # Add new keywords, avoiding duplicates (compare in lowercase)
            for keyword in keywords:
                keyword_lower = keyword.lower() if isinstance(keyword, str) else keyword
                if keyword_lower not in merged_keywords_lower:
                    merged_keywords.append(keyword_lower)
                    merged_keywords_lower.append(keyword_lower)

        payload = {
            "query": """
                mutation updateFlow($id: ID!, $input: FlowInput!) {
                    updateFlow(id: $id, input: $input) {
                        flow {
                            id
                            name
                            keywords
                        }
                        errors {
                            key
                            message
                        }
                    }
                }
            """,
            "variables": {
                "id": str(flow_id),
                "input": {
                    "name": flow_name,
                    "keywords": merged_keywords
                }
            }
        }
        return self._api_graphql_post_with_reauth(payload)

    def create_group(self, label, description=None, is_restricted=False):
        """
        Create a new group in Glific.

        Args:
            label (str): Group label (required by Glific; must be unique per org).
            description (str, optional): Group description.
            is_restricted (bool): Maps to Glific isRestricted.

        Returns:
            dict: Raw JSON response from Glific GraphQL API.
        """
        if not label:
            frappe.throw("Group label is required")

        group_input = {"label": label, "isRestricted": bool(is_restricted)}
        if description:
            group_input["description"] = description

        payload = {
            "query": """
                mutation createGroup($input: GroupInput!) {
                    createGroup(input: $input) {
                        group {
                            id
                            label
                            isRestricted
                            description
                        }
                        errors {
                            key
                            message
                        }
                    }
                }
            """,
            "variables": {"input": group_input},
        }
        return self._api_graphql_post_with_reauth(payload)

    def add_contact_to_group(self, contact_id, group_id):
        """
        Add a single Glific contact to a Glific group (createContactGroup).

        Returns:
            dict: Raw JSON response from Glific GraphQL API.
        """
        if not contact_id or not group_id:
            frappe.throw("contact_id and group_id are required")

        payload = {
            "query": """
                mutation createContactGroup($input: ContactGroupInput!) {
                    createContactGroup(input: $input) {
                        contactGroup {
                            id
                            contact {
                                id
                                name
                            }
                            group {
                                id
                                label
                            }
                        }
                        errors {
                            key
                            message
                        }
                    }
                }
            """,
            "variables": {
                "input": {
                    "contactId": int(contact_id),
                    "groupId": int(group_id),
                }
            },
        }
        return self._api_graphql_post_with_reauth(payload)

    def update_group_contacts(self, group_id, add_contact_ids=None, delete_contact_ids=None):
        """
        Bulk add/remove contacts for a Glific group (updateGroupContacts).

        Returns:
            dict: Raw JSON response from Glific GraphQL API.
        """
        if not group_id:
            frappe.throw("group_id is required")

        add_contact_ids = add_contact_ids or []
        delete_contact_ids = delete_contact_ids or []

        if not add_contact_ids and not delete_contact_ids:
            frappe.throw("add_contact_ids or delete_contact_ids must be provided")

        # Glific GroupContactsInput uses non-null list fields ([ID]!); omitting a key sends null and fails validation.
        inp = {
            "groupId": int(group_id),
            "addContactIds": [int(x) for x in add_contact_ids],
            "deleteContactIds": [int(x) for x in delete_contact_ids],
        }

        payload = {
            "query": """
                mutation updateGroupContacts($input: GroupContactsInput!) {
                    updateGroupContacts(input: $input) {
                        groupContacts {
                            id
                            group {
                                label
                            }
                            contact {
                                name
                            }
                        }
                        numberDeleted
                    }
                }
            """,
            "variables": {
                "input": inp
            },
        }
        return self._api_graphql_post_with_reauth(payload)

    def delete_group(self, group_id, timeout=DELETE_GROUP_TIMEOUT):
        """
        Delete a Glific group (collection) via deleteGroup mutation.

        Returns:
            dict: Raw JSON response from Glific GraphQL API.
        """
        if not group_id:
            frappe.throw("group_id is required")

        payload = {
            "query": """
                mutation deleteGroup($id: ID!) {
                    deleteGroup(id: $id) {
                        errors {
                            key
                            message
                        }
                    }
                }
            """,
            "variables": {"id": int(group_id)},
        }
        return self._api_graphql_post_with_reauth(payload, timeout=timeout, context="delete")

    def list_groups(self, gql_filter=None, limit=50, offset=0):
        """
        List Glific groups (collections) with optional GroupFilter.

        Returns:
            dict: Raw JSON response from Glific GraphQL API.
        """
        payload = {
            "query": """
                query groups($filter: GroupFilter, $opts: Opts) {
                    groups(filter: $filter, opts: $opts) {
                        id
                        label
                        isRestricted
                        contactsCount
                        usersCount
                    }
                }
            """,
            "variables": {
                "filter": gql_filter or {},
                "opts": {"limit": int(limit), "offset": int(offset), "order": "ASC"},
            },
        }
        return self._api_graphql_post_with_reauth(payload)

    def get_group(self, group_id):
        """
        Fetch a single Glific group by id (detail fields for mirror DocTypes).

        Glific may return ``Group`` nested under ``group`` (GroupResult shape).

        Returns:
            dict: Raw JSON response from Glific GraphQL API.
        """
        if not group_id:
            frappe.throw("group_id is required")

        payload = {
            "query": """
                query group($id: ID!) {
                    group(id: $id) {
                        group {
                            id
                            label
                            isRestricted
                            description
                            contactsCount
                            usersCount
                            lastCommunicationAt
                        }
                        errors {
                            key
                            message
                        }
                    }
                }
            """,
            "variables": {"id": str(group_id)},
        }
        return self._api_graphql_post_with_reauth(payload)

    def list_contacts(self, gql_filter, limit=50, offset=0):
        """
        List Glific contacts with optional ContactFilter (e.g. includeGroups).
        """
        payload = {
            "query": """
                query contacts($filter: ContactFilter, $opts: Opts) {
                    contacts(filter: $filter, opts: $opts) {
                        id
                        name
                        phone
                        groups {
                            id
                        }
                    }
                }
            """,
            "variables": {
                "filter": gql_filter or {},
                "opts": {"limit": int(limit), "offset": int(offset), "order": "ASC"},
            },
        }
        return self._api_graphql_post_with_reauth(payload)

    def list_wa_groups(self, gql_filter=None, limit=50, offset=0):
        """
        List Glific WhatsApp groups (Maytapi-backed) with optional WaGroupFilter.

        Returns:
            dict: Raw JSON response from Glific GraphQL API.
        """
        payload = {
            "query": """
                query waGroups($filter: WaGroupFilter, $opts: Opts) {
                    waGroups(filter: $filter, opts: $opts) {
                        id
                        label
                        bspId
                        lastCommunicationAt
                    }
                }
            """,
            "variables": {
                "filter": gql_filter or {},
                "opts": {"limit": int(limit), "offset": int(offset), "order": "ASC"},
            },
        }
        return self._api_graphql_post_with_reauth(payload)

    def get_wa_group(self, wa_group_id):
        """
        Fetch a single Glific WhatsApp group by id.

        Returns:
            dict: Raw JSON response from Glific GraphQL API.
        """
        if not wa_group_id:
            frappe.throw("wa_group_id is required")

        payload = {
            "query": """
                query waGroup($id: ID!) {
                    waGroup(id: $id) {
                        waGroup {
                            id
                            label
                            bspId
                            lastCommunicationAt
                        }
                        errors {
                            key
                            message
                        }
                    }
                }
            """,
            "variables": {"id": str(wa_group_id)},
        }
        return self._api_graphql_post_with_reauth(payload)

    def list_contact_wa_group(self, wa_group_id, limit=50, offset=0):
        """
        List contacts belonging to a Glific WhatsApp group.

        Returns:
            dict: Raw JSON response from Glific GraphQL API.
        """
        if not wa_group_id:
            frappe.throw("wa_group_id is required")

        payload = {
            "query": """
                query listContactWaGroup($filter: ContactWaGroupFilter, $opts: Opts) {
                    listContactWaGroup(filter: $filter, opts: $opts) {
                        id
                        isAdmin
                        contact {
                            id
                            name
                            phone
                        }
                    }
                }
            """,
            "variables": {
                "filter": {"waGroupId": str(wa_group_id)},
                "opts": {"limit": int(limit), "offset": int(offset), "order": "ASC"},
            },
        }
        return self._api_graphql_post_with_reauth(payload)

    def count_contact_wa_group(self, wa_group_id):
        """
        Count contacts in a Glific WhatsApp group.

        Returns:
            dict: Raw JSON response from Glific GraphQL API.
        """
        if not wa_group_id:
            frappe.throw("wa_group_id is required")

        payload = {
            "query": """
                query countContactWaGroup($filter: ContactWaGroupFilter) {
                    countContactWaGroup(filter: $filter)
                }
            """,
            "variables": {"filter": {"waGroupId": str(wa_group_id)}},
        }
        return self._api_graphql_post_with_reauth(payload)

    def sync_wa_group_contacts(self):
        """
        Trigger Glific to refresh WhatsApp group membership from Maytapi.

        Returns:
            dict: Raw JSON response from Glific GraphQL API.
        """
        payload = {
            "query": """
                mutation syncWaGroupContacts {
                    syncWaGroupContacts {
                        message
                        errors {
                            key
                            message
                        }
                    }
                }
            """,
            "variables": {},
        }
        return self._api_graphql_post_with_reauth(payload, timeout=WA_MAYTAPI_SYNC_TIMEOUT, context="wa_sync")

    def _api_graphql_post_with_reauth(
        self, payload, retry=True, timeout=DEFAULT_GRAPHQL_TIMEOUT, context=None
    ):
        """
        Makes a POST to the /api endpoint with GraphQL payload. Handles 401 by refreshing token or re-login.
        Args:
            payload (dict): GraphQL payload with `query` and `variables`.
            retry (bool): Whether to retry on 401 errors.
            timeout (int): Read timeout in seconds for the HTTP POST.
        Returns:
            dict: JSON response from Glific API
        """
        url = self._make_api_url("/api")
        headers = self._get_headers(token=self.access_token)
        # logger.info(f"Making GraphQL POST to {url} with payload: {json.dumps(payload)}")
        # logger.info(f"Using headers: {json.dumps(headers)}")
        # logger.info(f"Payload: {payload}")
        response_data = self._post(url, payload, headers, timeout=timeout, context=context)

        if response_data.get("status_code") == 401 and retry:
            if self._recover_glific_auth():
                headers = self._get_headers(token=self.access_token)
                response_data = self._post(url, payload, headers, timeout=timeout, context=context)
                if response_data.get("status_code") != 401:
                    return response_data

            frappe.log_error("GraphQL auth retry failed after renew and password login.", "GraphQL Auth Retry Failed")
            frappe.throw("Authentication failed with Glific after retries (refresh & re-login).")

        """ if response_data.get("status_code") == 200:
            logger.info(f"GraphQL response: {json.dumps(response_data)}") """
        
        return response_data

    def optin_contact(self, phone, name):
        """
        Optin a contact in Glific
        """
        payload = {
            "query": """
                mutation optinContact($phone: String!, $name: String) {
                    optinContact(phone: $phone, name: $name) {
                        contact {
                            id
                            phone
                            name
                            optinTime
                            bspStatus
                        }
                        errors {
                            key
                            message
                        }
                    }
                }
            """,
            "variables": {
                "phone": phone,
                "name": name
            }
        }
        return self._api_graphql_post_with_reauth(payload)

@frappe.whitelist()
def connect_to_glific():
    frappe.only_for("System Manager")
    glific_settings = frappe.get_doc("Glific Settings")
    return glific_settings.connect_to_glific()


@frappe.whitelist()
def verify_glific_otp(otp):
    frappe.only_for("System Manager")
    glific_settings = frappe.get_doc("Glific Settings")
    return glific_settings.verify_glific_otp(otp)


@frappe.whitelist()
def resend_glific_otp():
    frappe.only_for("System Manager")
    glific_settings = frappe.get_doc("Glific Settings")
    return glific_settings.resend_glific_otp()
