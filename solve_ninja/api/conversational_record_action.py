import frappe
from solve_ninja.access import require_whatsapp


@frappe.whitelist(allow_guest=True)
def transcribe_audio(audio_url,contact_id,flow_id):    
    #logger.info(f"transcribe_audio called with audio_url: {audio_url}, contact_id: {contact_id}, flow_id: {flow_id}")
    require_whatsapp()
    frappe.enqueue(
        "solve_ninja.api.audio_transcribe.upload_and_create_sarvam_job",
        queue='short',
        audio_url=audio_url,
        callback_function = "solve_ninja.api.conversational_record_action.send_audio_output",
        callback_kwargs={"contact_id": contact_id, "flow_id": flow_id}
    )
    
    return {
        "status": "success",
        "message": "Audio submitted successfully",
    }


def send_audio_output(text, contact_id,flow_id):
    #logger.info(f"send_audio_output called with text: {text}, contact_id: {contact_id}, flow_id: {flow_id}")
    glific_settings = frappe.get_doc("Glific Settings")
    glific_settings.resume_glific_flow(
        flow_id=flow_id,
        contact_id=contact_id,
        result=text       ,
        
    )
