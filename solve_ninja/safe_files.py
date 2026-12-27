# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Safe handling of file names, file types and file paths that come from a caller."""

import os
import re

import frappe

IMAGE = frozenset({"jpg", "jpeg", "png", "gif", "webp", "heic", "heif"})
VIDEO = frozenset({"mp4", "mov", "webm"})
AUDIO = frozenset({"ogg", "oga", "opus", "webm", "wav", "mp3", "m4a", "mp4", "aac", "amr"})
DOCUMENT = frozenset({"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt"})
MEDIA = IMAGE | VIDEO | AUDIO | {"pdf"}


def _extensions_for(content: bytes) -> tuple:
	"""Extensions that match the content; the first one is used when the caller's does not fit."""
	if content.startswith(b"\xff\xd8\xff"):
		return ("jpg", "jpeg")
	if content.startswith(b"\x89PNG\r\n\x1a\n"):
		return ("png",)
	if content.startswith((b"GIF87a", b"GIF89a")):
		return ("gif",)
	if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
		return ("webp",)
	if content[:4] == b"RIFF" and content[8:12] == b"WAVE":
		return ("wav",)
	if content.startswith(b"\x1a\x45\xdf\xa3"):
		return ("webm",)
	if content.startswith(b"OggS"):
		return ("ogg", "oga", "opus")
	if content[4:8] == b"ftyp":
		if content[8:12] in (b"heic", b"heix", b"hevc", b"mif1", b"msf1"):
			return ("heic", "heif")
		return ("mp4", "mov", "m4a")
	if content.startswith(b"%PDF-"):
		return ("pdf",)
	if content.startswith(b"#!AMR"):
		return ("amr",)
	if content.startswith(b"ID3"):
		return ("mp3",)
	if len(content) > 1 and content[0] == 0xFF:
		if content[1] & 0xF6 == 0xF0:
			return ("aac",)
		if content[1] & 0xE0 == 0xE0:
			return ("mp3",)
	if content.startswith(b"PK\x03\x04"):
		return ("docx", "xlsx", "pptx")
	if content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
		return ("doc", "xls", "ppt")
	return ()


def safe_filename(original_name, content: bytes, allowed) -> str:
	"""
	Return a new file name for content sent by a caller.

	save_file uses the name as a path, so a caller's "../" would write outside the
	files folder. The type is taken from the content, not from the caller's name.
	"""
	base = re.split(r"[\\/]", str(original_name or ""))[-1]
	stem, _, extension = base.rpartition(".")
	extension = extension.lower()

	matches = [ext for ext in _extensions_for(content) if ext in allowed]
	if extension in matches:
		chosen = extension
	elif matches and matches[0] not in ("docx", "doc"):
		chosen = matches[0]
	elif extension == "txt" and "txt" in allowed and _is_plain_text(content):
		chosen = "txt"
	else:
		frappe.throw(frappe._("This file type is not allowed."), frappe.ValidationError)

	stem = re.sub(r"[^A-Za-z0-9]+", "-", stem or "").strip("-")[:60] or "file"
	return f"{stem}-{frappe.generate_hash(length=16)}.{chosen}"


def _is_plain_text(content: bytes) -> bool:
	try:
		content.decode("utf-8")
	except UnicodeDecodeError:
		return False
	return b"\x00" not in content


def recording_path(file_url, is_private: bool) -> str:
	"""Return the path of an uploaded recording. Refuses anything outside the files folder."""
	prefix = "/private/files/" if is_private else "/files/"
	file_url = str(file_url or "")
	folder = os.path.realpath(frappe.get_site_path("private" if is_private else "public", "files"))
	path = os.path.realpath(os.path.join(folder, file_url[len(prefix):]))

	if (
		not file_url.startswith(prefix)
		or os.path.commonpath([folder, path]) != folder
		or path.rsplit(".", 1)[-1].lower() not in AUDIO
		or not os.path.isfile(path)
	):
		frappe.throw(frappe._("Recording not found."), frappe.ValidationError)
	return path
