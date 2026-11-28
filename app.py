"""Outreach Queue - a human-in-the-loop LinkedIn outreach helper for small teams.

Admin pages (password protected): senders, leads, templates, dashboard.
Sender pages (private link per person): today's queue of ready-to-send drafts.

Nothing here logs in to LinkedIn or sends anything. Every message is sent by a
person, from their own browser, after reading it.
"""

import csv
import functools
import hmac
import io
import os
import secrets
import zipfile

from dotenv import load_dotenv

load_dotenv()  # read .env before the modules below look at environment variables

from flask import Flask, Response, abort, flash, jsonify, redirect, render_template, request, session, url_for

import db
import personalize

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
FOLLOWUP_DAYS = int(os.environ.get("FOLLOWUP_DAYS", "5"))


def create_app():
    db.init_db()
    app = Flask(__name__)
    app.secret_key = os.environ.get("SECRET_KEY") or _persistent_secret()
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=5 * 1024 * 1024)
    register_routes(app)
    # Resume any drafts that were waiting when the app last stopped.
    personalize.start_worker()
    return app


def _persistent_secret():
    secret = db.get_setting("secret_key")
    if not secret:
        secret = secrets.token_hex(32)
        db.set_setting("secret_key", secret)
    return secret


# ---------------------------------------------------------------- helpers

def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def admin_required(view):
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("login", next=request.path))
        expected = session.get("csrf", "")
        if request.method == "POST" and not (expected and hmac.compare_digest(request.form.get("csrf", ""), expected)):
            abort(400, "Form expired, please go back and try again.")
        return view(*args, **kwargs)

    return wrapper


HEADER_ALIASES = {
    "first_name": ["first_name", "firstname", "first name", "first"],
    "last_name": ["last_name", "lastname", "last name", "last", "surname"],
    "name": ["name", "full_name", "full name"],
    "company": ["company", "company_name", "company name", "organization", "organisation"],
    "role": ["role", "title", "job_title", "job title", "position", "headline"],
    "profile_url": ["profile_url", "linkedin_url", "linkedin", "url", "profile", "linkedin profile", "profile url"],
    "notes": ["notes", "note", "context", "personalization", "personalisation"],
    "kind": ["type", "kind", "connection"],
    "send": ["send", "send?", "approved", "include", "go"],
}

SEND_YES = {"yes", "y", "true", "1", "send", "x", "ja", "ok", "go"}
SEND_NO = {"no", "n", "false", "0", "hold", "skip", "nein", "later", "dont", "don't"}


def parse_send(value):
    """yes/no from the CSV's send column. Empty or unknown means "not specified" (None)."""
    v = (value or "").strip().lower()
    if v in SEND_YES:
        return True
    if v in SEND_NO:
        return False
    return None


def parse_leads_csv(text):
    reader = csv.DictReader(io.StringIO(text))
    headers = {(h or "").strip().lower(): h for h in (reader.fieldnames or [])}

    def pick(row, field):
        for alias in HEADER_ALIASES[field]:
            if alias in headers:
                value = row.get(headers[alias]) or ""
                if value.strip():
                    return value.strip()
        return ""

    leads = []
    for row in reader:
        first, last = pick(row, "first_name"), pick(row, "last_name")
        if not first and pick(row, "name"):
            first, _, last = pick(row, "name").partition(" ")
        kind_raw = pick(row, "kind").lower()
        kind = "connection" if kind_raw in ("connection", "connect", "new", "request", "connection_request", "yes") else "message"
        leads.append(
            {
                "first_name": first,
                "last_name": last.strip(),
                "company": pick(row, "company"),
                "role": pick(row, "role"),
                "profile_url": pick(row, "profile_url"),
                "notes": pick(row, "notes"),
                "kind": kind,
                "send": parse_send(pick(row, "send")),
            }
        )
    return leads


# ---------------------------------------------------------------- routes

def register_routes(app):
    app.jinja_env.globals.update(csrf_token=csrf_token, CONNECTION_NOTE_LIMIT=personalize.CONNECTION_NOTE_LIMIT)

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        return resp

    # ---- auth

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not ADMIN_PASSWORD:
            return render_template("setup_needed.html"), 503
        if request.method == "POST":
            if hmac.compare_digest(request.form.get("password", ""), ADMIN_PASSWORD):
                session.clear()
                session["admin"] = True
                nxt = request.args.get("next", "")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("dashboard"))
            flash("Wrong password.", "error")
        return render_template("login.html")

    @app.route("/logout", methods=["POST"])
    @admin_required
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # ---- dashboard

    @app.route("/")
    @admin_required
    def dashboard():
        return render_template(
            "dashboard.html",
            stats=db.sender_stats(),
            counts=db.status_counts(),
            failed=db.failed_messages(),
            followups=db.followups_due(FOLLOWUP_DAYS),
            templates=db.list_templates(),
            worker_running=personalize.worker_running(),
            api_key=personalize.api_key_configured(),
            model=personalize.MODEL,
            followup_days=FOLLOWUP_DAYS,
        )

    @app.route("/generate", methods=["POST"])
    @admin_required
    def generate():
        chosen = {}
        for kind in ("message", "connection"):
            value = request.form.get(f"template_{kind}")
            if value:
                chosen[kind] = int(value)
        for kind, template_id in chosen.items():
            db.set_setting(f"template_{kind}", str(template_id))  # remembered for the helper's alternate text
        queued = db.queue_drafts(chosen)
        personalize.start_worker()
        flash(f"Writing {queued} drafts. This page updates as they finish." if queued else "No new leads to write drafts for.", "ok")
        return redirect(url_for("dashboard"))

    @app.route("/retry-failed", methods=["POST"])
    @admin_required
    def retry_failed():
        n = db.requeue_failed()
        personalize.start_worker()
        flash(f"Retrying {n} drafts.", "ok")
        return redirect(url_for("dashboard"))

    @app.route("/progress")
    @admin_required
    def progress():
        c = db.status_counts()
        return jsonify(queued=c.get("queued", 0) + c.get("generating", 0), running=personalize.worker_running())

    @app.route("/export.csv")
    @admin_required
    def export_csv():
        out = io.StringIO()
        rows = db.export_rows()
        writer = csv.writer(out)
        writer.writerow(["first_name", "last_name", "company", "role", "profile_url", "type", "sender", "status",
                         "message", "sent_at", "replied_at", "followed_up_at"])
        for r in rows:
            writer.writerow([r[k] if r[k] is not None else "" for k in r.keys()])
        return Response(out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=outreach-export.csv"})

    # ---- senders

    @app.route("/senders", methods=["GET", "POST"])
    @admin_required
    def senders():
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            if name:
                db.add_sender(name, request.form.get("daily_cap") or 20)
                moved = db.assign_unassigned()
                flash(f"Added {name}." + (f" Assigned {moved} waiting leads." if moved else ""), "ok")
            return redirect(url_for("senders"))
        return render_template("senders.html", senders=db.sender_stats())

    @app.route("/senders/<int:sender_id>", methods=["POST"])
    @admin_required
    def sender_update(sender_id):
        action = request.form.get("action")
        if action == "save":
            db.update_sender(sender_id, request.form.get("name", ""), request.form.get("daily_cap") or 20,
                             request.form.get("active") == "on")
            flash("Saved.", "ok")
        elif action == "new_link":
            db.reset_sender_token(sender_id)
            flash("New private link created. The old link no longer works.", "ok")
        elif action == "delete":
            db.delete_sender(sender_id)
            flash("Sender removed. Their leads are now unassigned.", "ok")
        return redirect(url_for("senders"))

    # ---- leads

    @app.route("/leads", methods=["GET", "POST"])
    @admin_required
    def leads():
        if request.method == "POST":
            upload = request.files.get("file")
            pasted = request.form.get("pasted", "")
            text = upload.read().decode("utf-8-sig", errors="replace") if upload and upload.filename else pasted
            if not text.strip():
                flash("Choose a CSV file or paste CSV text.", "error")
            else:
                rows = parse_leads_csv(text)
                added, dupes, invalid, updated = db.add_leads(rows)
                held = sum(1 for r in rows if r["send"] is False)
                msg = f"Imported {added} leads."
                if held:
                    msg += f" {held} marked send = no are held back."
                if updated:
                    msg += f" Updated the send setting of {updated} people already in the list."
                if dupes:
                    msg += f" Skipped {dupes} already in the list."
                if invalid:
                    msg += f" Skipped {invalid} rows without a LinkedIn profile URL."
                flash(msg, "ok" if added or updated else "error")
            return redirect(url_for("leads"))
        return render_template("leads.html", leads=db.list_leads(), senders=db.list_senders(active_only=True))

    @app.route("/leads/assign", methods=["POST"])
    @admin_required
    def leads_assign():
        db.assign_unassigned()
        flash("Spread unassigned leads across active senders.", "ok")
        return redirect(url_for("leads"))

    @app.route("/leads/<int:lead_id>", methods=["POST"])
    @admin_required
    def lead_update(lead_id):
        action = request.form.get("action")
        if action == "delete":
            db.delete_lead(lead_id)
        elif action in ("hold", "release"):
            db.set_hold(lead_id, action == "hold")
        else:
            sender = request.form.get("sender_id")
            db.reassign_lead(lead_id, int(sender) if sender else None)
        return redirect(url_for("leads"))

    # ---- templates

    @app.route("/templates", methods=["GET", "POST"])
    @admin_required
    def templates():
        if request.method == "POST":
            if request.form.get("action") == "delete":
                db.delete_template(int(request.form["id"]))
                flash("Template deleted.", "ok")
            else:
                body = request.form.get("body", "").strip()
                name = request.form.get("name", "").strip() or "Untitled"
                kind = "connection" if request.form.get("kind") == "connection" else "message"
                if body:
                    db.save_template(int(request.form["id"]) if request.form.get("id") else None, name, kind, body)
                    flash("Template saved.", "ok")
            return redirect(url_for("templates"))
        return render_template("templates.html", templates=db.list_templates())

    # ---- sender queue (private link, no password)

    def sender_or_404(token):
        sender = db.sender_by_token(token)
        if not sender:
            abort(404)
        return sender

    @app.route("/s/<token>")
    def queue(token):
        sender = sender_or_404(token)
        done_today = db.sent_today(sender["id"])
        remaining = max(0, sender["daily_cap"] - done_today)
        drafts = db.sender_queue(sender["id"])
        return render_template(
            "queue.html",
            sender=sender,
            token=token,
            drafts=drafts[:remaining],
            waiting_total=len(drafts),
            done_today=done_today,
            remaining=remaining,
            followups=db.followups_due(FOLLOWUP_DAYS, sender["id"]),
            awaiting=db.sender_awaiting_reply(sender["id"]),
            followup_days=FOLLOWUP_DAYS,
        )

    @app.route("/s/<token>/api/queue")
    def queue_api(token):
        """Today's drafts as JSON, for the Chrome helper extension."""
        sender = sender_or_404(token)
        done_today = db.sent_today(sender["id"])
        remaining = max(0, sender["daily_cap"] - done_today)
        drafts = db.sender_queue(sender["id"])[:remaining]

        # The helper checks on LinkedIn whether you're already connected, so it needs both texts:
        # the draft as written (for the lead's type) and the same lead filled into the other template.
        def alternate_text(m, other_kind):
            template_id = db.get_setting(f"template_{other_kind}")
            template = db.get_template(int(template_id)) if template_id else None
            if template is None or template["kind"] != other_kind:
                template = next((t for t in db.list_templates() if t["kind"] == other_kind), None)
            return personalize.fill_template(template["body"], m, m["custom_line"]) if template else ""

        def texts(m):
            if m["kind"] == "connection":
                return alternate_text(m, "message") or m["body"], m["body"]
            return m["body"], alternate_text(m, "connection")

        items = []
        for m in drafts:
            message_text, note_text = texts(m)
            items.append({
                "id": m["id"],
                "first_name": m["first_name"],
                "last_name": m["last_name"],
                "company": m["company"],
                "role": m["role"],
                "profile_url": m["profile_url"],
                "kind": m["kind"],
                "body": m["body"],
                "message_text": message_text,
                "note_text": note_text,
            })
        return jsonify(
            sender=sender["name"],
            daily_cap=sender["daily_cap"],
            sent_today=done_today,
            remaining=remaining,
            drafts=items,
        )

    @app.route("/extension.zip")
    def extension_zip():
        """The Chrome helper extension, zipped, so senders can install it without GitHub."""
        ext_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extension")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, _, files in os.walk(ext_dir):
                for name in sorted(files):
                    path = os.path.join(root, name)
                    zf.write(path, os.path.join("outreach-queue-extension", os.path.relpath(path, ext_dir)))
        return Response(buf.getvalue(), mimetype="application/zip",
                        headers={"Content-Disposition": "attachment; filename=outreach-queue-extension.zip"})

    @app.route("/s/<token>/m/<int:message_id>", methods=["POST"])
    def queue_action(token, message_id):
        sender = sender_or_404(token)
        msg = db.get_message_for_sender(message_id, sender["id"])
        if not msg:
            abort(404)
        data = request.get_json(silent=True) or request.form
        action = data.get("action")
        if "body" in data and msg["status"] == "draft":
            db.update_message(message_id, body=str(data["body"])[:8000])
        if action == "sent":
            if msg["status"] != "draft":
                return jsonify(ok=False, error="Already handled."), 409
            if db.sent_today(sender["id"]) >= sender["daily_cap"]:
                return jsonify(ok=False, error="Daily limit reached. Come back tomorrow."), 429
            db.update_message(message_id, status="sent", sent_at=db.now())
            # The helper reports what it actually sent after checking the profile.
            if data.get("kind") in ("message", "connection"):
                db.set_lead_kind(msg["lead_id"], data["kind"])
        elif action == "skip" and msg["status"] == "draft":
            db.update_message(message_id, status="skipped")
        elif action == "replied" and msg["status"] == "sent":
            db.update_message(message_id, status="replied", replied_at=db.now())
        elif action == "followed_up" and msg["status"] == "sent":
            db.update_message(message_id, followed_up_at=db.now())
        elif action not in (None, "save"):
            return jsonify(ok=False, error="That action doesn't apply to this message."), 409
        return jsonify(ok=True)

    @app.errorhandler(404)
    def not_found(_):
        return render_template("not_found.html"), 404


app = create_app()

if __name__ == "__main__":
    from waitress import serve

    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"Outreach Queue running at http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}")
    serve(app, host=host, port=port)
