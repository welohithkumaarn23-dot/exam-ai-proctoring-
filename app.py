"""
AI-Based Online Exam Proctoring System (ProctorAI)
Main Flask Application Entrypoint with Flask-SocketIO, Flask-Login, and CSRF Protection.
"""
import os
from flask import Flask, jsonify, render_template, request
from flask_login import LoginManager, current_user
from flask_socketio import SocketIO, join_room
from flask_wtf.csrf import CSRFError, CSRFProtect

from config import Config
from models_auth import User
from routes.admin_routes import admin_bp
from routes.auth_routes import auth_bp
from routes.proctoring_routes import proctoring_bp
from routes.student_routes import student_bp

csrf = CSRFProtect()
login_manager = LoginManager()
socketio = SocketIO(cors_allowed_origins="*", async_mode="threading")


def create_app() -> Flask:
    Config.ensure_directories()

    app = Flask(__name__)
    app.config.from_object(Config)

    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please sign in to access this page."
    login_manager.login_message_category = "warning"

    socketio.init_app(app)
    app.extensions["socketio"] = socketio

    @login_manager.user_loader
    def load_user(user_id):
        try:
            return User.get_by_id(int(user_id))
        except Exception:
            return None

    # Register blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(proctoring_bp)
    app.register_blueprint(admin_bp)

    # Jinja template filters
    @app.template_filter("pretty_label")
    def pretty_label(val):
        if not val:
            return ""
        return str(val).replace("_", " ").title()

    @app.template_filter("fmt_dt")
    def fmt_dt(val):
        if not val:
            return "—"
        try:
            return val.strftime("%d %b %Y, %I:%M %p")
        except Exception:
            return str(val)

    # Security response headers
    @app.after_request
    def apply_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    # Error handlers
    @app.errorhandler(CSRFError)
    def handle_csrf_error(e):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": f"Security token invalid: {e.description}"}), 400
        return render_template("errors/error.html", code=400, title="Security Token Expired", message="Please refresh the page and try again."), 400

    @app.errorhandler(403)
    def forbidden(e):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Access forbidden."}), 403
        return render_template("errors/error.html", code=403, title="Access Denied", message="You do not have permission to access this resource."), 403

    @app.errorhandler(404)
    def not_found(e):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Resource not found."}), 404
        return render_template("errors/error.html", code=404, title="Page Not Found", message="The requested page could not be found."), 404

    @app.errorhandler(500)
    def server_error(e):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Internal server error."}), 500
        return render_template("errors/error.html", code=500, title="Server Error", message="An unexpected error occurred. Please check database connectivity and try again."), 500

    # Real-time SocketIO events (Admin live monitoring room)
    @socketio.on("join_admin")
    def on_join_admin():
        if current_user.is_authenticated and current_user.role == "admin":
            join_room("admins")

    return app


app = create_app()


if __name__ == "__main__":
    print(f"[ProctorAI] Starting server on http://{Config.HOST}:{Config.PORT}")
    socketio.run(
        app,
        host=Config.HOST,
        port=Config.PORT,
        debug=Config.DEBUG,
        use_reloader=False,
        allow_unsafe_werkzeug=True,
    )
