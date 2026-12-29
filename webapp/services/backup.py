"""Database-independent backup: every table as JSON, plus uploaded files, in one zip."""
import base64
import json
import zipfile
from datetime import date, datetime
from pathlib import Path

from flask import current_app
from sqlalchemy import Date, DateTime, LargeBinary, Numeric, text

from ..extensions import db
from ..models import utcnow


def encode(value):
    if isinstance(value, bytes):
        return base64.b64encode(value).decode()
    return value.isoformat() if isinstance(value, (date, datetime)) else str(value)


def create(folder):
    path = Path(folder)
    path.mkdir(parents=True, exist_ok=True)
    target = path / f"bb-backup-{utcnow():%Y%m%d-%H%M%S}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for table in db.metadata.sorted_tables:
            rows = [dict(r._mapping) for r in db.session.execute(table.select())]
            out.writestr(f"tables/{table.name}.json", json.dumps(rows, default=encode))
        uploads = current_app.config["UPLOAD_DIR"]
        if uploads and Path(uploads).is_dir():
            for file in Path(uploads).iterdir():
                if file.is_file():
                    out.write(file, f"uploads/{file.name}")
    return target


def decode(column, value):
    if value is None:
        return None
    if isinstance(column.type, LargeBinary):
        return base64.b64decode(value)
    if isinstance(column.type, DateTime):
        return datetime.fromisoformat(value)
    if isinstance(column.type, Date):
        return date.fromisoformat(value)
    if isinstance(column.type, Numeric):
        from decimal import Decimal
        return Decimal(str(value))
    return value


def restore(path):
    """All or nothing: one transaction replaces every table."""
    rows_done = files_done = 0
    with zipfile.ZipFile(path) as source:
        names = set(source.namelist())
        for table in reversed(db.metadata.sorted_tables):
            db.session.execute(table.delete())
        for table in db.metadata.sorted_tables:
            member = f"tables/{table.name}.json"
            if member not in names:
                continue
            rows = [{k: decode(table.c[k], v) for k, v in row.items() if k in table.c}
                    for row in json.loads(source.read(member))]
            if rows:
                db.session.execute(table.insert(), rows)
                rows_done += len(rows)
            # PostgreSQL keeps its own counter for new ids, so move it past the restored ones.
            if db.engine.dialect.name == "postgresql" and "id" in table.c and table.c.id.type.python_type is int:
                db.session.execute(text(
                    f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {table.name}), 0) + 1, false)"))
        uploads = current_app.config["UPLOAD_DIR"]
        if uploads:
            Path(uploads).mkdir(parents=True, exist_ok=True)
            for name in names:
                if name.startswith("uploads/"):
                    # Only the file name is used, so a crafted zip cannot write elsewhere.
                    base = Path(name).name
                    if base:
                        (Path(uploads) / base).write_bytes(source.read(name))
                        files_done += 1
    db.session.commit()
    return rows_done, files_done
