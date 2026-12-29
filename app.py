"""Entry point. `python app.py` for local use, `gunicorn app:app` on a server."""
import os

from webapp import create_app

app = create_app()

def prepare_local_database():
    """On your own computer, bring the database up to date before starting."""
    from flask_migrate import upgrade

    from webapp.config import ROOT
    from webapp.permissions import seed
    from webapp.seeding import seed_modules

    with app.app_context():
        upgrade(directory=str(ROOT / "migrations"))
        seed()
        seed_modules()


if __name__ == "__main__":
    # Servers run the upgrade as a separate deployment step instead.
    if not app.config["PRODUCTION"]:
        prepare_local_database()
    app.run(debug=os.getenv("FLASK_DEBUG") == "1" and not app.config["PRODUCTION"])
