import frappe
from frappe.utils.file_manager import save_file

from solve_ninja.safe_files import AUDIO, DOCUMENT, IMAGE, safe_filename

@frappe.whitelist(methods=["POST"])
def upload_file():
    file = frappe.request.files.get("file")
    is_private = frappe.form_dict.get("is_private")

    if file is None or not file:
        frappe.throw("No file attached")

    content = file.read()
    filename = safe_filename(file.filename, content, IMAGE | AUDIO | DOCUMENT)

    return save_file(filename, content, None, None, is_private=is_private)
