"""Profile photos on the dashboards."""
import io

from PIL import Image

from test_modules import q, site  # noqa: F401  (site is a fixture)
from test_stage2 import app  # noqa: F401
from webapp.extensions import db
from webapp.models import UserPhoto
from webapp.services import backup


def picture(fmt="PNG", size=(900, 600)):
    out = io.BytesIO()
    Image.new("RGBA" if fmt == "PNG" else "RGB", size, "red").save(out, fmt)
    out.seek(0)
    return out


def send(client, data, name="me.png"):
    return client.post("/app/profile/photo", data={"photo": (data, name)},
                       content_type="multipart/form-data", follow_redirects=True)


def test_photo_on_every_dashboard(site):
    app, ids, c = site
    boss, learner = c["boss"], c["lara"]
    assert b"Add photo" in boss.get("/app/").data
    assert boss.get("/app/photo").status_code == 404
    assert b"Photo saved" in send(boss, picture()).data
    for page in ("/app/", "/app/profile"):
        assert b'alt="Photo of' in boss.get(page).data
    reply = boss.get("/app/photo")
    assert reply.mimetype == "image/jpeg" and Image.open(io.BytesIO(reply.data)).size == (512, 512)
    # Nobody gets someone else's picture, and signed-out visitors get none.
    assert learner.get("/app/photo").status_code == 404
    assert app.test_client().get("/app/photo").status_code == 302
    for page in ("/app/", "/app/learning"):
        assert b"Add photo" in learner.get(page).data
    send(learner, picture("JPEG"), "me.jpg")
    for page in ("/app/", "/app/learning"):
        assert b'alt="Photo of' in learner.get(page).data


def test_bad_uploads_backup_and_removal(site, tmp_path):
    app, ids, c = site
    boss = c["boss"]
    assert b"JPG, PNG or WebP picture" in send(boss, io.BytesIO(b"<svg></svg>"), "x.png").data
    assert b"larger than 5 MB" in send(boss, io.BytesIO(b"0" * (5 * 1024 * 1024 + 1))).data
    send(boss, picture())
    saved = boss.get("/app/photo").data
    with app.app_context():
        archive = backup.create(tmp_path)
        backup.restore(archive)
        assert db.session.query(UserPhoto).one().data == saved
    boss.post("/app/profile/photo/remove")
    with app.app_context():
        assert db.session.query(UserPhoto).count() == 0
