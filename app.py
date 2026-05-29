import io
import json
import os
import asyncio
import threading
import random
import time
import zipfile
from pathlib import Path
from dotenv import load_dotenv
from flask import Flask, request, jsonify, render_template, session, redirect, url_for, send_file
from flask_session import Session
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.functions.phone import (
    RequestCallRequest,
    DiscardCallRequest,
    CreateGroupCallRequest,
    DiscardGroupCallRequest,
)
from telethon.tl.types import (
    PhoneCallProtocol,
    PhoneCallDiscardReasonHangup,
    InputGroupCall,
)
from telethon.errors import (
    SessionPasswordNeededError,
    PhoneCodeInvalidError,
    PhoneCodeExpiredError,
    FloodWaitError,
)

load_dotenv()

BASE_DIR = Path(__file__).parent
API_ID = os.getenv("API_ID")
API_HASH = os.getenv("API_HASH")
SECRET_KEY = os.getenv("SECRET_KEY", "change-me-please")
ALLOWED_IPS = [ip.strip() for ip in os.getenv("ALLOWED_IPS", "").split(",") if ip.strip()]
PORT = int(os.getenv("PORT", 8090))
SESSION_STRING_FILE = BASE_DIR / "session.string"
TARGETS_FILE = BASE_DIR / "targets.json"

# Cooldown between individual /call and /callgroup requests (not applied inside /callall)
CALL_COOLDOWN = int(os.getenv("CALL_COOLDOWN", 60))
# How long each call rings in /callall mode (seconds)
CALLALL_DURATION = int(os.getenv("CALLALL_DURATION", 60))

app = Flask(__name__)
app.secret_key = SECRET_KEY
app.config["SESSION_TYPE"] = "filesystem"
app.config["SESSION_FILE_DIR"] = str(BASE_DIR / "flask_sessions")
app.config["SESSION_PERMANENT"] = True
Session(app)

# ---------------------------------------------------------------------------
# Async event loop — runs in a dedicated background thread
# ---------------------------------------------------------------------------

_loop = asyncio.new_event_loop()
_client = None


def _run_loop(loop):
    asyncio.set_event_loop(loop)
    loop.run_forever()


threading.Thread(target=_run_loop, args=(_loop,), daemon=True).start()


def run_async(coro, timeout=180):
    """Run a coroutine on the background event loop and block until done."""
    future = asyncio.run_coroutine_threadsafe(coro, _loop)
    return future.result(timeout=timeout)


# ---------------------------------------------------------------------------
# Telegram client
# ---------------------------------------------------------------------------

def _load_session_string() -> str:
    if SESSION_STRING_FILE.exists():
        return SESSION_STRING_FILE.read_text().strip()
    return ""


def _save_session_string(client: TelegramClient) -> None:
    SESSION_STRING_FILE.write_text(client.session.save())


def get_client():
    global _client
    if _client is None:
        _client = TelegramClient(
            StringSession(_load_session_string()),
            int(API_ID),
            API_HASH,
            loop=_loop,
            device_model="Samsung Galaxy S23",
            system_version="Android 14",
            app_version="10.3.2",
            lang_code="en",
            system_lang_code="en-US",
        )
    return _client


def is_authorized():
    try:
        client = get_client()
        run_async(client.connect(), timeout=15)
        return run_async(client.is_user_authorized(), timeout=15)
    except Exception:
        return False


def check_config():
    if not API_ID or not API_HASH:
        return "API_ID and API_HASH are not set. Edit your .env file."
    try:
        int(API_ID)
    except ValueError:
        return "API_ID must be a number. Check your .env file."
    return None


# ---------------------------------------------------------------------------
# Rate limiting (only for individual /call and /callgroup endpoints)
# ---------------------------------------------------------------------------

_last_call_time: float = 0.0
_rate_lock = threading.Lock()


def check_rate_limit():
    elapsed = time.time() - _last_call_time
    remaining = CALL_COOLDOWN - elapsed
    return max(0.0, remaining)


def consume_rate_limit():
    """Mark a call as started. Returns wait seconds if still in cooldown."""
    global _last_call_time
    with _rate_lock:
        wait = check_rate_limit()
        if wait > 0:
            return wait
        _last_call_time = time.time()
        return 0


# ---------------------------------------------------------------------------
# Targets storage
# ---------------------------------------------------------------------------

def load_targets() -> list:
    if not TARGETS_FILE.exists():
        return []
    try:
        return json.loads(TARGETS_FILE.read_text())
    except Exception:
        return []


def save_targets(targets: list):
    TARGETS_FILE.write_text(json.dumps(targets, indent=2))


# ---------------------------------------------------------------------------
# /callall job state
# ---------------------------------------------------------------------------

_callall_job = {
    "running": False,
    "started_at": None,
    "targets": [],
    "results": [],
    "current": None,
    "done": False,
}
_callall_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Core Telegram call functions
# ---------------------------------------------------------------------------

async def _do_call(phone: str, ring_seconds: float = 9.0):
    """Initiate a Telegram call, let it ring, then hang up."""
    client = get_client()
    await client.connect()
    await asyncio.sleep(random.uniform(1.0, 2.5))

    try:
        entity = await client.get_entity(phone)
    except Exception:
        return {
            "ok": False,
            "error": f"Could not resolve {phone}. They need a Telegram account and must be in your contacts or share a common chat.",
        }

    protocol = PhoneCallProtocol(
        min_layer=92,
        max_layer=92,
        udp_p2p=True,
        udp_reflector=True,
        library_versions=["5.0.0"],
    )

    try:
        result = await client(RequestCallRequest(
            user_id=entity,
            random_id=int.from_bytes(os.urandom(4), "big"),
            protocol=protocol,
            video=False,
        ))
        call = result.phone_call
        await asyncio.sleep(ring_seconds)
        await client(DiscardCallRequest(
            peer=call,
            duration=0,
            reason=PhoneCallDiscardReasonHangup(),
            connection_id=0,
        ))
        return {"ok": True, "message": f"Call sent to {phone} ({int(ring_seconds)}s ring → missed call)."}
    except FloodWaitError as e:
        return {"ok": False, "error": f"Flood limit — wait {e.seconds}s."}
    except Exception as e:
        return {"ok": False, "error": str(e)}


async def _do_group_call(group: str, duration: float = 15.0):
    """Start a voice chat in a group, hold it open, then end it."""
    client = get_client()
    await client.connect()
    await asyncio.sleep(random.uniform(1.0, 2.5))

    try:
        entity = await client.get_entity(group)
    except Exception:
        return {
            "ok": False,
            "error": f"Could not find group '{group}'. Use @username or numeric ID. You must be a member.",
        }

    try:
        result = await client(CreateGroupCallRequest(
            peer=entity,
            random_id=int.from_bytes(os.urandom(4), "big"),
            rtmp_stream=False,
            schedule_date=None,
        ))

        # Extract InputGroupCall from the Updates object
        group_call_obj = None
        for upd in getattr(result, "updates", []):
            c = getattr(upd, "call", None)
            if c is not None:
                group_call_obj = c
                break

        await asyncio.sleep(duration)

        if group_call_obj is not None:
            try:
                await client(DiscardGroupCallRequest(
                    call=InputGroupCall(
                        id=group_call_obj.id,
                        access_hash=group_call_obj.access_hash,
                    )
                ))
            except Exception:
                pass

        return {"ok": True, "message": f"Voice chat started in '{group}' ({int(duration)}s) — all members notified."}
    except FloodWaitError as e:
        return {"ok": False, "error": f"Flood limit — wait {e.seconds}s."}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------------------
# /callall background worker
# ---------------------------------------------------------------------------

def _callall_worker(targets: list, duration: int):
    global _callall_job
    results = []

    for i, t in enumerate(targets):
        with _callall_lock:
            _callall_job["current"] = t
            _callall_job["results"] = results.copy()

        kind = t.get("type", "phone")
        value = t.get("value", "")
        label = t.get("label") or value

        try:
            if kind == "phone":
                res = run_async(_do_call(value, ring_seconds=float(duration)), timeout=duration + 30)
            else:
                res = run_async(_do_group_call(value, duration=float(duration)), timeout=duration + 30)
        except Exception as e:
            res = {"ok": False, "error": str(e)}

        res["target"] = label
        res["value"] = value
        results.append(res)

        # Small pause between targets
        if i < len(targets) - 1:
            time.sleep(random.uniform(3.0, 6.0))

    with _callall_lock:
        _callall_job["running"] = False
        _callall_job["done"] = True
        _callall_job["current"] = None
        _callall_job["results"] = results


# ---------------------------------------------------------------------------
# IP check helper
# ---------------------------------------------------------------------------

def ip_allowed():
    if not ALLOWED_IPS:
        return True
    ip = request.headers.get("X-Forwarded-For", request.remote_addr)
    return ip in ALLOWED_IPS


# ---------------------------------------------------------------------------
# Routes — pages
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    err = check_config()
    if err:
        return render_template("setup.html", error=err)
    if not is_authorized():
        return redirect(url_for("login"))
    return render_template("dashboard.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    err = check_config()
    if err:
        return render_template("setup.html", error=err)
    if is_authorized():
        return redirect(url_for("index"))

    error = None
    step = session.get("login_step", "phone")

    if request.method == "POST":
        action = request.form.get("action")

        if action == "send_code":
            phone = request.form.get("phone", "").strip()
            if not phone:
                error = "Please enter your phone number."
            else:
                try:
                    client = get_client()
                    run_async(client.connect(), timeout=15)
                    r = run_async(client.send_code_request(phone), timeout=30)
                    session["phone"] = phone
                    session["phone_code_hash"] = r.phone_code_hash
                    session["login_step"] = "code"
                    step = "code"
                except FloodWaitError as e:
                    error = f"Too many attempts — wait {e.seconds}s."
                except Exception as e:
                    error = f"Failed to send code: {e}"

        elif action == "verify_code":
            phone = session.get("phone")
            code = request.form.get("code", "").strip()
            if not code:
                error = "Please enter the verification code."
            else:
                try:
                    client = get_client()
                    run_async(client.sign_in(phone, code), timeout=30)
                    _save_session_string(client)
                    session.pop("login_step", None)
                    session.pop("phone", None)
                    return redirect(url_for("index"))
                except SessionPasswordNeededError:
                    session["login_step"] = "2fa"
                    step = "2fa"
                except PhoneCodeInvalidError:
                    error = "Invalid code. Try again."
                except PhoneCodeExpiredError:
                    error = "Code expired. Request a new one."
                    session.pop("login_step", None)
                    step = "phone"
                except Exception as e:
                    error = f"Sign-in failed: {e}"

        elif action == "verify_2fa":
            password = request.form.get("password", "")
            try:
                client = get_client()
                run_async(client.sign_in(password=password), timeout=30)
                _save_session_string(client)
                session.pop("login_step", None)
                return redirect(url_for("index"))
            except Exception as e:
                error = f"2FA failed: {e}"

        elif action == "resend":
            session.pop("login_step", None)
            session.pop("phone", None)
            step = "phone"

    return render_template("login.html", step=step, error=error, phone=session.get("phone", ""))


@app.route("/logout", methods=["POST"])
def logout():
    global _client
    try:
        run_async(get_client().log_out(), timeout=15)
    except Exception:
        pass
    _client = None
    if SESSION_STRING_FILE.exists():
        SESSION_STRING_FILE.unlink()
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Routes — API: targets management
# ---------------------------------------------------------------------------

@app.route("/api/targets", methods=["GET"])
def api_targets_get():
    return jsonify({"ok": True, "targets": load_targets()})


@app.route("/api/targets", methods=["POST"])
def api_targets_add():
    data = request.get_json(force=True)
    kind = data.get("type", "phone")
    value = (data.get("value") or "").strip()
    label = (data.get("label") or "").strip()

    if not value:
        return jsonify({"ok": False, "error": "value is required"}), 400
    if kind not in ("phone", "group"):
        return jsonify({"ok": False, "error": "type must be 'phone' or 'group'"}), 400

    targets = load_targets()
    if any(t["value"] == value for t in targets):
        return jsonify({"ok": False, "error": "This target is already in the list"}), 409

    targets.append({"type": kind, "value": value, "label": label or value})
    save_targets(targets)
    return jsonify({"ok": True, "targets": targets})


@app.route("/api/targets/<int:idx>", methods=["DELETE"])
def api_targets_delete(idx):
    targets = load_targets()
    if idx < 0 or idx >= len(targets):
        return jsonify({"ok": False, "error": "Index out of range"}), 404
    targets.pop(idx)
    save_targets(targets)
    return jsonify({"ok": True, "targets": targets})


@app.route("/api/targets/reorder", methods=["POST"])
def api_targets_reorder():
    data = request.get_json(force=True)
    new_order = data.get("order", [])
    targets = load_targets()
    if sorted(new_order) != list(range(len(targets))):
        return jsonify({"ok": False, "error": "Invalid order"}), 400
    targets = [targets[i] for i in new_order]
    save_targets(targets)
    return jsonify({"ok": True, "targets": targets})


# ---------------------------------------------------------------------------
# Routes — API: single call / group call
# ---------------------------------------------------------------------------

@app.route("/call")
def route_call():
    if not ip_allowed():
        return jsonify({"ok": False, "error": "Forbidden"}), 403
    err = check_config()
    if err:
        return jsonify({"ok": False, "error": err}), 500

    phone = (request.args.get("") or request.args.get("phone") or "").strip()
    if not phone:
        return jsonify({"ok": False, "error": "Phone required. /call?=+1234567890"}), 400
    if not is_authorized():
        return jsonify({"ok": False, "error": "Not logged in"}), 401

    wait = consume_rate_limit()
    if wait:
        return jsonify({"ok": False, "error": f"Rate limit: wait {int(wait)}s", "retry_after": int(wait)}), 429

    try:
        return jsonify(run_async(_do_call(phone, ring_seconds=random.uniform(7, 11)), timeout=90))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/callgroup")
def route_callgroup():
    if not ip_allowed():
        return jsonify({"ok": False, "error": "Forbidden"}), 403
    err = check_config()
    if err:
        return jsonify({"ok": False, "error": err}), 500

    group = (request.args.get("") or request.args.get("group") or "").strip()
    duration = max(5, min(int(request.args.get("duration", 15)), 60))
    if not group:
        return jsonify({"ok": False, "error": "Group required. /callgroup?=@mygroup"}), 400
    if not is_authorized():
        return jsonify({"ok": False, "error": "Not logged in"}), 401

    wait = consume_rate_limit()
    if wait:
        return jsonify({"ok": False, "error": f"Rate limit: wait {int(wait)}s", "retry_after": int(wait)}), 429

    try:
        return jsonify(run_async(_do_group_call(group, duration=float(duration)), timeout=duration + 30))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


# ---------------------------------------------------------------------------
# Routes — API: callall
# ---------------------------------------------------------------------------

@app.route("/callall", methods=["POST", "GET"])
def route_callall():
    if not ip_allowed():
        return jsonify({"ok": False, "error": "Forbidden"}), 403
    if not is_authorized():
        return jsonify({"ok": False, "error": "Not logged in"}), 401

    with _callall_lock:
        if _callall_job["running"]:
            return jsonify({"ok": False, "error": "A callall job is already running. Check /callall/status"}), 409

    # Support custom target list via JSON body, or use saved targets
    custom = None
    if request.method == "POST":
        body = request.get_json(force=True, silent=True) or {}
        custom = body.get("targets")

    targets = custom if custom is not None else load_targets()
    if not targets:
        return jsonify({"ok": False, "error": "No targets configured. Add targets on the dashboard first."}), 400

    duration = int(request.args.get("duration", CALLALL_DURATION))
    duration = max(10, min(duration, 120))

    with _callall_lock:
        _callall_job.update({
            "running": True,
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "targets": targets,
            "results": [],
            "current": None,
            "done": False,
        })

    threading.Thread(target=_callall_worker, args=(targets, duration), daemon=True).start()

    return jsonify({
        "ok": True,
        "message": f"Started calling {len(targets)} target(s) one by one ({duration}s each). Poll /callall/status for progress.",
        "target_count": len(targets),
        "duration_each": duration,
    })


@app.route("/callall/status")
def route_callall_status():
    with _callall_lock:
        job = dict(_callall_job)
    return jsonify({"ok": True, **job})


@app.route("/callall/stop", methods=["POST"])
def route_callall_stop():
    with _callall_lock:
        _callall_job["running"] = False
        _callall_job["done"] = True
    return jsonify({"ok": True, "message": "Stop signal sent. Current call will finish, then sequence stops."})


# ---------------------------------------------------------------------------
# Routes — status & download
# ---------------------------------------------------------------------------

@app.route("/status")
def route_status():
    return jsonify({
        "ok": True,
        "authorized": is_authorized(),
        "call_cooldown_remaining": int(check_rate_limit()),
        "callall_running": _callall_job["running"],
    })


@app.route("/download")
def route_download():
    """Stream the telegram-caller folder as a zip file."""
    buf = io.BytesIO()
    skip = {".session", ".string", "__pycache__", "flask_sessions", ".env", "venv"}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in BASE_DIR.rglob("*"):
            if f.is_file() and not any(s in f.parts for s in skip) and not any(f.name.endswith(s) for s in [".pyc", ".session"]):
                zf.write(f, Path("telegram-caller") / f.relative_to(BASE_DIR))
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name="telegram-caller.zip")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    os.makedirs(app.config["SESSION_FILE_DIR"], exist_ok=True)
    print(f"\n  Telegram Caller  →  http://localhost:{PORT}")
    print(f"  Single call:       /call?=+1234567890")
    print(f"  Group alert:       /callgroup?=@mygroup")
    print(f"  Call all targets:  POST /callall")
    print(f"  Download zip:      /download\n")
    app.run(host="0.0.0.0", port=PORT, debug=False)
