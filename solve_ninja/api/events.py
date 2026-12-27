import frappe
from solve_ninja.access import is_service, may_act_for, save_review
import json
from frappe import _
from frappe.exceptions import DuplicateEntryError
from samaaja.api.common import custom_response
from werkzeug.wrappers import Response


@frappe.whitelist(allow_guest=True)
def get_list_skill_for_action_subtype(action_subtype: str):
   
    if not action_subtype:
        return custom_response(message="Action subtype is required", status_code=400, error=True)
    energy_point_rules = frappe.get_all("Energy Point Rule", fields=["badge","condition"], distinct=True)
        
    skills = [
        {"name": energy_point_rule.badge, "condition": energy_point_rule.condition}
        for energy_point_rule in energy_point_rules
        if energy_point_rule.condition and action_subtype.lower()   in energy_point_rule.condition.lower()]

    for skill in skills:
        microskills = frappe.get_all("Microskill", fields=["level","title","description"], filters={"active": 1,"badge":skill["name"]}, distinct=True)
        skill["microskills"] = microskills
    
    return custom_response(message="Skills fetched successfully", data={"skills": skills}, status_code=200, error=False)


@frappe.whitelist(allow_guest=True)
def get_list_event_type():
    event_types = frappe.get_all("Event Type", fields=["name"], filters={"is_group": 1}, distinct=True)
    event_types = [event_type.name for event_type in event_types]
    return custom_response(message="Event types fetched successfully", data={"event_types": event_types}, status_code=200, error=False)

@frappe.whitelist(allow_guest=True)
def get_list_sub_event_type():
    event_types = frappe.get_all("Event Type", fields=["name"], filters={"is_group": 0}, distinct=True)
    event_types = [event_type.name for event_type in event_types]
    return custom_response(message="Event types fetched successfully", data={"event_sub_types": event_types}, status_code=200, error=False)


@frappe.whitelist(allow_guest=True)
def get_list_event_category():
    event_categories = frappe.get_all("Event Category", fields=["name"], distinct=True)
    event_categories = [event_category.name for event_category in event_categories]
    return custom_response(message="Event categories fetched successfully", data={"event_categories": event_categories}, status_code=200, error=False)

@frappe.whitelist(allow_guest=True)
def get_list_event_subcategory():
    event_subcategories = frappe.get_all("Event Sub Category", fields=["name"], distinct=True)
    event_subcategories = [event_subcategory.name for event_subcategory in event_subcategories]
    return custom_response(message="Event subcategories fetched successfully", data={"event_sub_categories": event_subcategories}, status_code=200, error=False)


@frappe.whitelist()
def get_action_html(action):
    action = frappe.db.get_value('Events', action, ['*'], as_dict=1)

    action_html = f"""<div class="action_item">
                <div class="action_item_head">
                    <p>
                        <svg viewBox="0 0 20 20">
                            <path fill="#51A76A"
                                d="M10.25,2.375c-4.212,0-7.625,3.413-7.625,7.625s3.413,7.625,7.625,7.625s7.625-3.413,7.625-7.625S14.462,2.375,10.25,2.375M10.651,16.811v-0.403c0-0.221-0.181-0.401-0.401-0.401s-0.401,0.181-0.401,0.401v0.403c-3.443-0.201-6.208-2.966-6.409-6.409h0.404c0.22,0,0.401-0.181,0.401-0.401S4.063,9.599,3.843,9.599H3.439C3.64,6.155,6.405,3.391,9.849,3.19v0.403c0,0.22,0.181,0.401,0.401,0.401s0.401-0.181,0.401-0.401V3.19c3.443,0.201,6.208,2.965,6.409,6.409h-0.404c-0.22,0-0.4,0.181-0.4,0.401s0.181,0.401,0.4,0.401h0.404C16.859,13.845,14.095,16.609,10.651,16.811 M12.662,12.412c-0.156,0.156-0.409,0.159-0.568,0l-2.127-2.129C9.986,10.302,9.849,10.192,9.849,10V5.184c0-0.221,0.181-0.401,0.401-0.401s0.401,0.181,0.401,0.401v4.651l2.011,2.008C12.818,12.001,12.818,12.256,12.662,12.412">
                            </path>
                        </svg>
                        <span>{ frappe.utils.pretty_date(action.creation) }</span>
                    </p>
                </div><h3>{action.title}</h3>"""

    if action.location_name:
        action_html = f"""{action_html}<p>
            <svg viewBox="0 0 20 20">
                <path fill="#51A76A"
                    d="M10,1.375c-3.17,0-5.75,2.548-5.75,5.682c0,6.685,5.259,11.276,5.483,11.469c0.152,0.132,0.382,0.132,0.534,0c0.224-0.193,5.481-4.784,5.483-11.469C15.75,3.923,13.171,1.375,10,1.375 M10,17.653c-1.064-1.024-4.929-5.127-4.929-10.596c0-2.68,2.212-4.861,4.929-4.861s4.929,2.181,4.929,4.861C14.927,12.518,11.063,16.627,10,17.653 M10,3.839c-1.815,0-3.286,1.47-3.286,3.286s1.47,3.286,3.286,3.286s3.286-1.47,3.286-3.286S11.815,3.839,10,3.839 M10,9.589c-1.359,0-2.464-1.105-2.464-2.464S8.641,4.661,10,4.661s2.464,1.105,2.464,2.464S11.359,9.589,10,9.589">
                </path>
            </svg></p>"""
    
    if action.location_name:
        action_html = f"""{action_html}<p><span>{action.location_name}</span></p>"""
    
    if action.description:
        action_html = f"""{action_html}<p>{action.description}</p>"""

    action_html = f"""{action_html}</div>"""
    
    return action_html

@frappe.whitelist(allow_guest=True)
def submit_event_review(action):
    # frappe.errprint(action)
    return save_review("Events Review", action)

def _refuse_other_people(data, event_id=None):
    """Members may only write their own actions. Services may write for anyone."""
    if is_service():
        return None
    if event_id and not may_act_for(frappe.db.get_value("Events", event_id, "user")):
        return custom_response(message=_("Not permitted"), status_code=403, error=True)
    # Members cannot approve their action or award themselves skills.
    for field in ("owner", "name", "status", "verified_by", "highlight", "skills"):
        data.pop(field, None)
    data["user"] = frappe.session.user
    return None


@frappe.whitelist()
def create_events():
    try:
        try:
            data = json.loads(frappe.request.data)
        except Exception:
            return custom_response(message=_("Invalid JSON body"), status_code=400, error=True)

        if not data:
            return custom_response(message=_("Missing JSON body"), status_code=400, error=True)

        method = frappe.request.method.upper()
        existing = method == "PUT" and frappe.db.exists("Events", data.get("event_id") or "")
        refused = _refuse_other_people(data, existing)
        if refused:
            return refused

        skills = data.pop("skills", None)
        event_id = data.get("event_id")
        data["doctype"] = "Events"

        if method == "PUT":
            if not event_id or not frappe.db.exists("Events", event_id):
                return custom_response(message=_("Event not found for update"), status_code=404, error=True)

            doc = frappe.get_doc("Events", event_id)
            doc.update(data)
            doc.flags.ignore_permissions = True
            doc.save()

            # Handle Energy Point Logs update/delete for PUT
            skills_ = []
            if skills and isinstance(skills, list) and doc.user and frappe.db.exists("User", doc.user):
                # Get existing energy point logs for this event
                existing_logs = frappe.get_all("Energy Point Log", 
                    filters={
                        "reference_doctype": "Events",
                        "reference_name": doc.name,
                        "user": doc.user
                    },
                    fields=["name", "badge", "microskill"]
                )
                
                # Create a set of existing badges for quick lookup
                existing_badges = {log.badge for log in existing_logs}
                
                # Process new skills
                new_badges = set()
                for skill in skills:
                    label = skill.get("label", "")
                    summary = skill.get("summary", "")
                    microskill = None
                    if skill.get("level") and label:
                        microskill = frappe.db.get_value("Microskill", {"level": skill.get("level"), "badge": label})
                    if label:  # Only process if label exists
                        new_badges.add(label)
                        
                        # Check if this badge already exists
                        existing_log = next((log for log in existing_logs if log.badge == label), None)
                        
                        if existing_log:
                            # Update existing log
                            energy_log = frappe.get_doc("Energy Point Log", existing_log.name)
                            energy_log.update({
                                "reason": summary,
                                "microskill": microskill
                            })
                            energy_log.flags.ignore_permissions = True
                            energy_log.save()
                            skills_.append(energy_log)
                        else:
                            # Create new log
                            energy_log = frappe.new_doc("Energy Point Log")
                            energy_log.update({
                                "user": doc.user,
                                "type": "Auto",
                                "points": 100,
                                "rule": label,
                                "reason": summary,
                                "reference_doctype": "Events",
                                "reference_name": doc.name,
                                "badge": label,
                                "microskill": microskill,
                                "reverted": 0,
                                "seen": 0
                            })
                            energy_log.flags.ignore_permissions = True
                            energy_log.insert()
                            skills_.append(energy_log)
                
                # Delete logs that are no longer in the new skills list
                badges_to_delete = existing_badges - new_badges
                for badge_to_delete in badges_to_delete:
                    logs_to_delete = frappe.get_all("Energy Point Log",
                        filters={
                            "reference_doctype": "Events",
                            "reference_name": doc.name,
                            "user": doc.user,
                            "badge": badge_to_delete
                        },
                        fields=["name"]
                    )
                    
                    for log_to_delete in logs_to_delete:
                        frappe.delete_doc("Energy Point Log", log_to_delete.name, ignore_permissions=True)

        elif method == "POST":
            doc = frappe.get_doc(data)
            doc.flags.ignore_permissions = True
            doc.insert(set_name=event_id)

            # Only create Energy Point Logs on POST
            skills_ = []
            if skills and isinstance(skills, list) and doc.user and frappe.db.exists("User", doc.user):
                for skill in skills:
                    # Extract skill data with new format
                    label = skill.get("label", "")
                    summary = skill.get("summary", "")
                    microskill = None
                    if skill.get("level") and label:
                        microskill = frappe.db.get_value("Microskill", {"level": skill.get("level"), "badge": label})
                    
                    energy_log = frappe.new_doc("Energy Point Log")
                    energy_log.update({
                        "user": doc.user,
                        "type": "Auto",
                        "points": 100,
                        "rule": label,  # badge -> label
                        "reason": summary,  # reason -> summary
                        "reference_doctype": "Events",
                        "reference_name": doc.name,
                        "badge": label,  # badge -> label
                        "microskill": microskill,  # updated field
                        "reverted": 0,
                        "seen": 0
                    })
                    energy_log.flags.ignore_permissions = True
                    energy_log.insert()
                    skills_.append(energy_log)
        else:
            return custom_response(message=_("Unsupported method"), status_code=405, error=True)

        # After every badge in this request is inserted, and before the response.
        # The job is sent only once this commit succeeds. A queue failure stays here.
        try:
            from solve_ninja.services.badge_lines import queue_badge_lines

            queue_badge_lines(doc.name)
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"Badge lines queue failed for {doc.name}")

        frappe.db.commit()

        result = doc.as_dict()
        result["skills"] = [log.as_dict() for log in skills_] if skills_ else []

        return custom_response(message=result)

    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "Create or Update Event Error")
        return custom_response(
            message="An unexpected error occurred",
            data={"error": str(e)},
            status_code=500,
            error=True
        )


def _validate_update_request(data):
    """
    Validate the request data for event update.
    
    Args:
        data (dict): The request data containing event information
        
    Returns:
        Response or None: Returns a custom error response if validation fails,
                         None if validation passes
    """
    if not data:
        return custom_response(message=_("Missing JSON body"), status_code=400, error=True)
    
    event_id = data.get("event_id")
    if not event_id:
        return custom_response(message=_("Event ID is required for update"), status_code=400, error=True)
        
    if not frappe.db.exists("Events", event_id):
        return custom_response(message=_("Event not found"), status_code=404, error=True)
    
    return None  # No validation errors


def _update_event_document(event_id, data):
    """
    Update the event document with new data.
    
    Args:
        event_id (str): The ID of the event to update
        data (dict): The data to update the event with
        
    Returns:
        Document: The updated Events document object
    """
    # Remove event_id from data as it's not a field in the Events doctype
    data.pop("event_id", None)
    data["doctype"] = "Events"

    # Get the existing document and update it
    doc = frappe.get_doc("Events", event_id)
    doc.update(data)
    doc.flags.ignore_permissions = True
    doc.save()
    
    return doc


def _update_event_skills(doc, skills):
    """
    Handle skills updates for the event.
    
    This method manages Energy Point Log entries (skills) associated with an event.
    It can add new skills, update existing ones, and remove skills that are no longer
    in the request.
    
    Args:
        doc (Document): The Events document object
        skills (dict, optional): Dictionary of skills with badge as key and reason as value
        
    Returns:
        list: List of Energy Point Log document objects that were created or updated
    """
    skills_ = []
    
    if skills is not None and doc.user and frappe.db.exists("User", doc.user):
        if isinstance(skills, dict):
            # Get existing skills for this event
            existing_skills = frappe.get_all("Energy Point Log", filters={
                "user": doc.user,
                "reference_doctype": "Events",
                "reference_name": doc.name
            }, fields=["name", "badge"])
            
            existing_badges = {skill.badge: skill.name for skill in existing_skills}
            
            # Process skills from request
            for badge, reason in skills.items():
                if badge in existing_badges:
                    # Update existing skill provision
                    energy_log = frappe.get_doc("Energy Point Log", existing_badges[badge])
                    energy_log.reason = reason
                    energy_log.flags.ignore_permissions = True
                    energy_log.save()
                    existing_badges.pop(badge)  # Remove from list to track processed
                else:
                    # Create new skill provision
                    energy_log = frappe.new_doc("Energy Point Log")
                    energy_log.update({
                        "user": doc.user,
                        "type": "Auto",
                        "points": 100,
                        "rule": badge,
                        "reason": reason,
                        "reference_doctype": "Events",
                        "reference_name": doc.name,
                        "badge": badge,
                        "reverted": 0,
                        "seen": 0
                    })
                    energy_log.flags.ignore_permissions = True
                    energy_log.insert()
                
                skills_.append(energy_log)
            
            # Remove skills that are no longer in the request
            for remaining_badge, skill_name in existing_badges.items():
                frappe.delete_doc("Energy Point Log", skill_name, ignore_permissions=True)
    
    return skills_


@frappe.whitelist()
def update_events():
    """
    Update an existing event via POST request.
    
    This API endpoint allows updating an existing event with new data including
    event details and associated skills. The method validates the request,
    updates the event document, manages skills (Energy Point Log entries),
    and returns the updated event information.
    
    Expected JSON payload:
        {
            "event_id": "string",  # Required: ID of the event to update
            "title": "string",     # Optional: Event title
            "description": "string", # Optional: Event description
            "location_name": "string", # Optional: Event location
            "skills": {            # Optional: Skills dictionary
                "skill_badge": "reason"
            }
        }
    
    Returns:
        Response: JSON response containing the updated event data and skills,
                 or error response if validation/update fails
    """
    try:
        try:
            data = json.loads(frappe.request.data)
        except Exception:
            return custom_response(message=_("Invalid JSON body"), status_code=400, error=True)

        # Validate request data
        validation_error = _validate_update_request(data)
        if validation_error:
            return validation_error

        refused = _refuse_other_people(data, data.get("event_id"))
        if refused:
            return refused

        # Extract skills and event_id
        skills = data.pop("skills", None)
        event_id = data.get("event_id")

        # Update the event document
        doc = _update_event_document(event_id, data)

        # Handle skills updates
        skills_ = _update_event_skills(doc, skills)

        # Prepare response
        result = doc.as_dict()
        result["skills"] = [log.as_dict() for log in skills_] if skills_ else []

        return custom_response(message=result)

    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "Update Event Error")
        return custom_response(
            message="An unexpected error occurred",
            data={"error": str(e)},
            status_code=500,
            error=True
        )