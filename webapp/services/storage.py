"""Private file uploads. Files are only ever served through permission-checked views."""
import secrets
from pathlib import Path

from flask import abort, current_app, send_file
from flask_login import current_user

from ..extensions import db
from ..models_modules import StoredFile

MAX_BYTES = 10 * 1024 * 1024
ZIP, OLE = b"PK\x03\x04", b"\xd0\xcf\x11\xe0"
TYPES = {  # extension: (content type, accepted first bytes; None = plain text)
    "pdf": ("application/pdf", [b"%PDF-"]),
    "png": ("image/png", [b"\x89PNG\r\n\x1a\n"]),
    "jpg": ("image/jpeg", [b"\xff\xd8\xff"]), "jpeg": ("image/jpeg", [b"\xff\xd8\xff"]),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", [ZIP]),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", [ZIP]),
    "pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", [ZIP]),
    "doc": ("application/msword", [OLE]), "xls": ("application/vnd.ms-excel", [OLE]),
    "ppt": ("application/vnd.ms-powerpoint", [OLE]),
    "txt": ("text/plain", None), "csv": ("text/csv", None),
}
IMAGES = ("png", "jpg", "jpeg")


class UploadError(ValueError):
    pass


def folder():
    return current_app.config["UPLOAD_DIR"]


def save(upload, allowed=tuple(TYPES)):
    """Validate and store a file from request.files. Returns None if nothing was chosen."""
    if upload is None or not upload.filename:
        return None
    if not folder():
        raise UploadError("File uploads are off until permanent storage is configured (set UPLOAD_DIR).")
    name = upload.filename.replace("\\", "/").rsplit("/", 1)[-1].replace("\x00", "")[-180:]
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in allowed:
        raise UploadError("That file type is not allowed. Allowed: " + ", ".join(allowed) + ".")
    data = upload.read(MAX_BYTES + 1)
    if not data:
        raise UploadError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise UploadError("The file is larger than 10 MB.")
    content_type, signatures = TYPES[ext]
    if signatures is None:
        if b"\x00" in data:
            raise UploadError("That does not look like a text file.")
    elif not data.startswith(tuple(signatures)):
        raise UploadError(f"The contents do not match a .{ext} file.")
    stored = f"{secrets.token_hex(24)}.{ext}"
    path = Path(folder())
    path.mkdir(parents=True, exist_ok=True)
    (path / stored).write_bytes(data)
    record = StoredFile(original_name=name, stored_name=stored, size=len(data), content_type=content_type,
                        uploaded_by_id=current_user.id if current_user.is_authenticated else None)
    db.session.add(record)
    db.session.flush()
    return record


def send(record, inline=False):
    """The caller has already checked permission."""
    path = Path(folder() or "") / record.stored_name
    if not folder() or not path.is_file():
        abort(404)
    return send_file(path, mimetype=record.content_type, download_name=record.original_name,
                     as_attachment=not inline)
