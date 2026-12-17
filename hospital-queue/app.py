"""Starts Flask, registers the routes and the JSON error handler.

Run:  python app.py           (listens on 0.0.0.0:5000, prints the phone URL)
"""
import logging

from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException

from datetime import timedelta

import config
import db
from auth import AuthError
from queue_logic import QueueError


def create_app(overrides=None):
    app = Flask(__name__)
    app.config.update(DB_PATH=config.DB_PATH, PUBLIC_BASE_URL=config.PUBLIC_BASE_URL,
                      SECRET_KEY=config.SECRET_KEY,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=12))
    app.config.update(overrides or {})
    app.json.sort_keys = False

    # Make sure the tables exist (CREATE TABLE IF NOT EXISTS is safe to repeat).
    conn = db.connect(app.config["DB_PATH"])
    try:
        db.init_schema(conn)
        # New database: an empty clinic with no accounts (only the General
        # doctor type), so unzipping and running app.py is enough to start.
        if conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0] == 0:
            import seed
            seed.seed_empty(conn)
        app.config["FIRST_RUN"] = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    finally:
        conn.close()

    import api
    import auth
    import pages
    app.register_blueprint(api.bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(pages.bp)
    app.teardown_appcontext(db.close_db)

    @app.errorhandler(QueueError)
    def queue_error(e):
        return jsonify(error=e.message), e.status_code

    @app.errorhandler(AuthError)
    def auth_error(e):
        if request.path.startswith("/api/"):
            return jsonify(error=e.message), e.status_code
        return e.message, e.status_code

    @app.errorhandler(HTTPException)
    def http_error(e):
        if request.path.startswith("/api/"):
            return jsonify(error=e.description), e.code
        return e

    @app.errorhandler(Exception)
    def unexpected_error(e):
        app.logger.exception("Unhandled error")
        if request.path.startswith("/api/"):
            return jsonify(error="Internal server error"), 500
        return "Internal server error", 500

    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    application = create_app()
    try:
        import segno  # noqa: F401
    except ImportError:
        print("\n  !! QR codes are OFF: the 'segno' package is missing."
              "\n  !! Stop the server and run:  pip install -r requirements.txt")
    if application.config.get("FIRST_RUN"):
        print("\n  No accounts yet. The receptionist signs up first:"
              f"\n    {config.PUBLIC_BASE_URL}/signup/staff   (staff code: {config.STAFF_SIGNUP_CODE})"
              "\n  then adds the doctors with the + button. Patients sign up at /signup.")
    print(f"\n  Login     : {config.PUBLIC_BASE_URL}/login")
    print(f"  Reception : {config.PUBLIC_BASE_URL}/reception")
    print(f"  Display   : {config.PUBLIC_BASE_URL}/display")
    print(f"  Patients  : {config.PUBLIC_BASE_URL}/checkin")
    print(f"  API check : {config.PUBLIC_BASE_URL}/api/departments  (open this on a phone)\n")
    application.run(host=config.HOST, port=config.PORT, debug=config.DEBUG, threaded=True)
