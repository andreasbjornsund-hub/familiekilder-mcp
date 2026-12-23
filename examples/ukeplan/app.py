"""Ukeplan: one page that shows what the family has to remember.

Run locally:  python app.py
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Flask, abort, jsonify, redirect, request, send_file, send_from_directory, session

from tavle import classify, config, digest, dinner, extract, files, refresh, store
from tavle.sources import gcal, kidplan, spond, weather

app = Flask(__name__, static_folder="static", static_url_path="/static")

PASSWORD = os.environ.get("TAVLE_PASSWORD", "")
INGEST_TOKEN = os.environ.get("TAVLE_INGEST_TOKEN", "")
app.secret_key = (
    os.environ.get("TAVLE_SECRET")
    or hashlib.sha256(("ukeplan:" + (PASSWORD or uuid.uuid4().hex)).encode()).hexdigest()
)
app.config.update(
    PERMANENT_SESSION_LIFETIME=timedelta(days=365),  # a wall tablet stays signed in
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("FLY_APP_NAME")),
)
_failed: dict[str, list[float]] = {}


def family_emails() -> set[str]:
    cfg = config.load()
    return {e.lower() for e in cfg.get("allowed_emails", []) + cfg.get("admins", [])}


def allowed_emails() -> set[str]:
    """The family (from the config) plus the people an admin has let in."""
    return family_emails() | {m["email"] for m in store.members()}


def role() -> str:
    """admin: manages access. family: full use. guest: may look, not change."""
    email = session.get("email")
    if not email:
        return "family"  # password or open local use
    if email in {e.lower() for e in config.load().get("admins", [])}:
        return "admin"
    return "family" if email in family_emails() else "guest"


def signed_in() -> bool:
    if session.get("email"):
        return session["email"] in allowed_emails()  # removal from the list signs out
    if session.get("ok") is True:
        return True
    return not PASSWORD and not gcal.configured()


@app.before_request
def gate():
    open_paths = (
        "/login",
        "/healthz",
        "/api/ingest",
        "/auth/google",
        "/auth/callback",
        "/static/login.css",
        "/static/app.css",
        "/static/login.js",
        "/static/manifest.webmanifest",
        "/static/icon-180.png",
        "/static/icon-192.png",
        "/static/icon-512.png",
    )
    if request.path in open_paths:
        return None
    if signed_in():
        who = role()
        if request.path.startswith("/api/members") and who != "admin":
            return jsonify(error="bare for administratorer"), 403
        changes = request.method != "GET" and request.path not in ("/api/refresh",)
        if who == "guest" and (changes or request.args.get("kalender")):
            return jsonify(error="du har lesetilgang"), 403
        return None
    if request.path.startswith("/api/"):
        return jsonify(error="not signed in"), 401
    return redirect("/login")


@app.after_request
def headers(resp):
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith("/files/"):
        return resp
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'"
    )
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/healthz")
def healthz():
    return "ok"


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if gcal.configured():
            abort(404)  # password sign-in is off once Google sign-in is set up
        ip = request.headers.get("Fly-Client-IP") or request.remote_addr or "?"
        recent = [t for t in _failed.get(ip, []) if time.time() - t < 900]
        if len(recent) >= 8:
            return "For mange forsøk. Vent et kvarter.", 429
        given = request.form.get("password", "")
        if PASSWORD and hmac.compare_digest(given.encode(), PASSWORD.encode()):
            session.permanent = True
            session["ok"] = True
            return redirect("/")
        _failed[ip] = recent + [time.time()]
        time.sleep(1)
        return redirect("/login?feil=1")
    return send_from_directory("static", "login.html")


@app.get("/auth/google")
def auth_google():
    if not gcal.configured():
        abort(404)
    calendar = request.args.get("kalender") == "1"
    if calendar and (not signed_in() or role() == "guest"):
        return redirect("/login")
    state = secrets.token_urlsafe(24)
    session["oauth_state"] = state
    session["oauth_calendar"] = calendar
    hint = config.load().get("calendar_account") if calendar else None
    return redirect(gcal.auth_url(state, calendar, hint))


@app.get("/auth/callback")
def auth_callback():
    state = session.pop("oauth_state", None)
    calendar = session.pop("oauth_calendar", False)
    given = request.args.get("state", "")
    if (
        not state
        or not hmac.compare_digest(given.encode(), state.encode())
        or "code" not in request.args
    ):
        return redirect("/login?feil=avbrutt")
    try:
        who = gcal.exchange(request.args["code"])
    except Exception:
        return redirect("/login?feil=google")
    if not who["verified"] or who["email"] not in allowed_emails():
        return redirect("/login?feil=ikke-tilgang")
    if calendar:
        cfg = config.load()
        if who["email"] != str(cfg.get("calendar_account", "")).lower():
            return redirect("/?kalender=feil-konto")
        if not who["refresh_token"] or gcal.CAL_SCOPE not in who["scope"]:
            return redirect("/?kalender=ikke-godkjent")
        gcal.save_refresh_token(who["refresh_token"], who["email"])
        refresh.refresh_if_stale(force=True)
        return redirect("/?kalender=ok")  # keeps whoever was signed in signed in
    session.clear()
    session.permanent = True
    session["email"] = who["email"]
    return redirect("/")


@app.get("/logout")
def logout():
    session.clear()
    return redirect("/login")


@app.get("/")
def index():
    return send_from_directory("static", "index.html")


@app.get("/api/board")
def board():
    cfg = config.load()
    started = refresh.refresh_if_stale()
    tz = ZoneInfo(cfg["timezone"])
    today = datetime.now(tz).date()
    floor = (today - timedelta(days=14)).isoformat()
    items = []
    hidden = store.hidden_ids()
    for it in store.all_items():
        last_day = (it["end"] or it["start"])[:10]
        if last_day < today.isoformat() or it["start"][:10] < floor:
            continue
        it["hidden"] = it["id"] in hidden
        items.append(it)
    try:
        wx = weather.daily(cfg)
    except Exception:
        wx = {}
    return jsonify(
        today=today.isoformat(),
        now=datetime.now(tz).isoformat(timespec="minutes"),
        family=cfg["family_name"],
        demo=cfg["_demo"],
        children=cfg["children"],
        place=(cfg.get("weather") or {}).get("place"),
        weather=wx,
        items=items,
        sources=store.statuses(),
        refreshing=started or refresh.state()["running"],
        user=session.get("email"),
        role=role(),
        ai=extract.enabled(),
        labels=_labels(cfg),
        allow_replies=bool(cfg.get("allow_replies")),
        planned=cfg.get("planned_sources", []),
        digest=digest.current(),
        unread_chats=sum(1 for c in store.chats() if c["unread"]),
        dinners={
            d: {"text": r["text"], "source": r["source"]}
            for d, r in store.dinners(today.isoformat()).items()
        },
        new_messages=sum(
            1 for m in store.messages(40) if m["at"][:10] >= (today - timedelta(days=2)).isoformat()
        ),
        calendar={
            "wanted": gcal.configured() and bool(cfg.get("google_calendars")),
            "connected": gcal.connected(),
            "account": cfg.get("calendar_account"),
        },
        kidplan={
            "wanted": bool(cfg.get("kidplan", {}).get("enabled")),
            "connected": kidplan.connected(),
        },
        spond={"wanted": bool(cfg.get("spond", {}).get("enabled")), "connected": spond.connected()},
    )


def _labels(cfg: dict) -> dict:
    """Display names for sources that the family names itself (calendars, feeds, schools)."""
    out = {}
    for entry in cfg.get("google_calendars", []) + cfg.get("feeds", []):
        if entry.get("label"):
            out[entry["name"]] = entry["label"]
    for school in cfg.get("school_calendars", []):
        out[school["key"]] = school.get("name") or "Skolekalender"
    return out


@app.post("/api/refresh")
def do_refresh():
    refresh.refresh_if_stale(force=True)
    return jsonify(ok=True)


def _clean_item(raw: dict, cfg: dict) -> dict:
    title = str(raw.get("title", "")).strip()[:200]
    start = str(raw.get("start", "")).strip()
    if not title or not re.match(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}.*)?$", start):
        abort(400, "each item needs a title and a start (YYYY-MM-DD or YYYY-MM-DDTHH:MM)")
    end = str(raw.get("end") or "").strip() or None
    if end and not re.match(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}.*)?$", end):
        abort(400, "bad end")
    kind = raw.get("kind")
    if kind not in (
        None,
        "",
        "frist",
        "ma_svare",
        "ta_med",
        "husk",
        "kamp",
        "arrangement",
        "til_info",
    ):
        abort(400, "unknown kind")
    names = {c["name"] for c in cfg["children"]}
    item = {
        "id": str(raw.get("id") or hashlib.sha1(f"{title}|{start}".encode()).hexdigest()[:16])[
            :120
        ],
        "title": title,
        "start": start,
        "end": end,
        "all_day": "T" not in start,
        "kind": kind or None,
        "child": raw.get("child") if raw.get("child") in names else None,
        "location": (str(raw["location"])[:200] if raw.get("location") else None),
        "note": (str(raw["note"])[:600] if raw.get("note") else None),
        "url": (
            str(raw["url"])[:500] if str(raw.get("url") or "").startswith("https://") else None
        ),
        "cancelled": bool(raw.get("cancelled")),
        "recurring": bool(raw.get("recurring")),
    }
    return classify.finish(item, cfg)


@app.post("/api/ingest")
def ingest():
    """Push items from outside (a scheduled Claude task, a script, a Shortcut).

    Header: Authorization: Bearer <TAVLE_INGEST_TOKEN>
    Body:   {"source": "kidplan", "replace": true, "items": [{"title", "start", ...}]}
    """
    given = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not INGEST_TOKEN or not hmac.compare_digest(given.encode(), INGEST_TOKEN.encode()):
        return jsonify(error="bad token"), 401
    body = request.get_json(force=True, silent=True) or {}
    source = str(body.get("source", ""))
    if not re.match(r"^[a-z0-9_-]{2,30}$", source) or source == "manuell":
        return jsonify(error="source must be a short lower-case name"), 400
    raw_items = body.get("items")
    if not isinstance(raw_items, list) or len(raw_items) > 500:
        return jsonify(error="items must be a list of at most 500"), 400
    cfg = config.load()
    items = [_clean_item(r, cfg) for r in raw_items]
    store.replace_source(source, items, keep_missing=not body.get("replace", True))
    store.set_status(source, True, "mottatt", len(items))
    return jsonify(ok=True, count=len(items))


@app.post("/api/hide")
def hide():
    """Take one item out of the view (or put it back). The calendar itself is not touched."""
    body = request.get_json(force=True, silent=True) or {}
    item_id = str(body.get("id", ""))[:300]
    if not item_id:
        abort(400)
    store.set_hidden(item_id, body.get("hidden", True) is not False)
    return jsonify(ok=True)


@app.post("/api/spond/start")
def spond_start():
    """Sign in to Spond; Spond then sends the user a one-time code."""
    try:
        return jsonify(spond.start_login())
    except Exception as exc:
        return jsonify(error=str(exc)), 502


@app.post("/api/spond/verify")
def spond_verify():
    code = re.sub(r"\D", "", str((request.get_json(force=True, silent=True) or {}).get("code", "")))
    if not 4 <= len(code) <= 8:
        return jsonify(error="Skriv inn koden fra Spond."), 400
    try:
        spond.verify(code)
    except Exception as exc:
        return jsonify(error=str(exc)), 400
    refresh.refresh_if_stale(force=True)
    return jsonify(ok=True)


@app.post("/api/kidplan/connect")
def kidplan_connect():
    """Sign in to KidPlan with what the user typed; only the session is kept."""
    body = request.get_json(force=True, silent=True) or {}
    user, password = str(body.get("user", "")).strip(), str(body.get("password", ""))
    if not user or not password:
        return jsonify(error="Skriv inn brukernavn og passord."), 400
    ip = request.headers.get("Fly-Client-IP") or request.remote_addr or "?"
    recent = [t for t in _failed.get("kp:" + ip, []) if time.time() - t < 900]
    if len(recent) >= 5:
        return jsonify(error="For mange forsøk. Vent et kvarter."), 429
    try:
        kidplan.connect(user, password)
    except Exception as exc:
        _failed["kp:" + ip] = recent + [time.time()]
        return jsonify(error=str(exc)), 400
    store.set_status("kidplan", False, "henter …")  # makes the next refresh fetch right away
    refresh.refresh_if_stale(force=True)
    return jsonify(ok=True)


@app.get("/api/messages")
def messages():
    rows = store.messages()
    for row in rows:
        try:
            row["extra"] = json.loads(row.get("extra") or "{}")
        except ValueError:
            row["extra"] = {}
    return jsonify(messages=rows)


@app.get("/files/<file_id>")
def file_get(file_id: str):
    """A stored attachment. Only pdf, images and docx are ever kept, so nothing here can run as a page."""
    rec = store.get_file(file_id) if re.fullmatch(r"[0-9a-f]{20}", file_id) else None
    if not rec or not files.path_for(rec).exists():
        abort(404)
    inline = rec["ctype"] == "application/pdf" or rec["ctype"].startswith("image/")
    resp = send_file(
        files.path_for(rec),
        mimetype=rec["ctype"],
        as_attachment=not inline,
        download_name=rec["name"],
        max_age=86400,
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


@app.get("/api/files/<file_id>/text")
def file_text(file_id: str):
    rec = store.get_file(file_id) if re.fullmatch(r"[0-9a-f]{20}", file_id) else None
    if not rec:
        abort(404)
    return jsonify(name=rec["name"], text=rec.get("text") or "")


@app.get("/api/chats")
def chats_list():
    rows = store.chats()
    for row in rows:
        row["messages"] = store.thread(row["id"])
    return jsonify(chats=rows)


@app.post("/api/chats/send")
def chats_send():
    """Send one reply in an existing conversation, on a signed-in family member's click."""
    body = request.get_json(force=True, silent=True) or {}
    chat_id, text = str(body.get("id", "")), str(body.get("text", "")).strip()
    chat = next((c for c in store.chats() if c["id"] == chat_id), None)
    if not config.load().get("allow_replies"):
        return jsonify(error="Svar fra tavla er ikke slått på."), 403
    if not chat or not chat["can_reply"]:
        return jsonify(error="Denne samtalen kan ikke besvares herfra."), 400
    if not 1 <= len(text) <= 2000:
        return jsonify(error="Meldingen må være mellom 1 og 2000 tegn."), 400
    if store.sent_last_hour() >= 12:
        return jsonify(error="For mange meldinger sendt den siste timen. Vent litt."), 429
    source, _, native = chat_id.partition(":")
    cfg = config.load()
    try:
        if source == "kidplan":
            kidplan.send(native, text, cfg)
        elif source == "spond":
            spond.send(native, text, cfg)
        else:
            return jsonify(error="Ukjent kilde."), 400
    except Exception as exc:
        return jsonify(error=str(exc)), 502
    store.log_sent(chat_id, session.get("email", ""))
    return jsonify(ok=True, messages=store.thread(chat_id))


@app.post("/api/dinner")
def dinner_set():
    body = request.get_json(force=True, silent=True) or {}
    day, text = str(body.get("day", "")), str(body.get("text", "")).strip()[:80]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        abort(400)
    store.set_dinner(day, text, session.get("email", ""), "app")
    return jsonify(ok=True)


_ai_calls: list[float] = []


def _ai_budget() -> bool:
    """At most 30 on-demand Claude calls an hour from the page."""
    now = time.time()
    _ai_calls[:] = [t for t in _ai_calls if now - t < 3600]
    if len(_ai_calls) >= 30:
        return False
    _ai_calls.append(now)
    return True


@app.post("/api/dinner/suggest")
def dinner_suggest():
    if not _ai_budget():
        return jsonify(error="For mange forespørsler den siste timen."), 429
    try:
        return jsonify(suggestions=dinner.suggest(config.load()))
    except Exception as exc:
        return jsonify(error=str(exc)), 502


@app.post("/api/say")
def say():
    """Free text from a parent: Claude places it as dinners and board items."""
    text = str((request.get_json(force=True, silent=True) or {}).get("text", "")).strip()
    if not 3 <= len(text) <= 600:
        return jsonify(error="Skriv en kort beskjed (3 til 600 tegn)."), 400
    if not _ai_budget():
        return jsonify(error="For mange forespørsler den siste timen."), 429
    cfg = config.load()
    try:
        added = dinner.say(text, cfg, session.get("email", ""))
    except Exception as exc:
        return jsonify(error=str(exc)), 502
    for raw in added["items"]:
        raw["id"] = uuid.uuid4().hex[:12]
        store.replace_source("manuell", [_clean_item(raw, cfg)], keep_missing=True)
    return jsonify(ok=True, added=added)


@app.get("/api/ukeplan")
def ukeplan():
    return jsonify(kidplan.week_plan())


@app.get("/api/members")
def members_list():
    cfg = config.load()
    admins = {e.lower() for e in cfg.get("admins", [])}
    fixed = [
        {"email": e, "role": "admin" if e in admins else "family", "fixed": True}
        for e in sorted(family_emails())
    ]
    invited = [
        {"email": m["email"], "role": "guest", "fixed": False, "added_by": m["added_by"]}
        for m in store.members()
        if m["email"] not in family_emails()
    ]
    return jsonify(members=fixed + invited)


@app.post("/api/members")
def members_add():
    email = str((request.get_json(force=True, silent=True) or {}).get("email", "")).strip().lower()
    if not re.match(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$", email) or len(email) > 120:
        return jsonify(error="Skriv inn en hel e-postadresse."), 400
    if len(store.members()) >= 50:
        return jsonify(error="Listen er full (50)."), 400
    store.add_member(email, session.get("email", ""))
    return jsonify(ok=True)


@app.delete("/api/members/<path:email>")
def members_remove(email: str):
    store.remove_member(email.strip().lower())  # that person is signed out on their next request
    return jsonify(ok=True)


@app.post("/api/manual")
def add_manual():
    cfg = config.load()
    raw = request.get_json(force=True, silent=True) or {}
    raw["id"] = uuid.uuid4().hex[:12]
    item = _clean_item(raw, cfg)
    store.replace_source("manuell", [item], keep_missing=True)
    return jsonify(ok=True)


@app.delete("/api/manual/<item_id>")
def delete_manual(item_id: str):
    store.delete_item(f"manuell:{item_id}")
    return jsonify(ok=True)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "8765")), debug=False)
