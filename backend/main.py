"""
FastAPI Backend for Conversational IVR Train Enquiry System

Author: Praveen
Project: Conversational IVR Modernization

Session model
-------------
Sessions are kept in memory for speed, AND every response carries a signed
`session_token` (compressed session JSON + HMAC-SHA256 signature). The browser
sends the token back with each request. On serverless hosting (Vercel), where
consecutive requests may land on different, short-lived instances that do not
share memory, the backend restores the conversation from the token instead of
failing with "Session not found". The HMAC signature means a client cannot
tamper with the state without the server noticing.
"""

import base64
import hashlib
import hmac
import json
import os
import sys
import uuid
import zlib
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Ensure backend/utils is always importable
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UTILS_DIR = os.path.join(BASE_DIR, "utils")
if UTILS_DIR not in sys.path:
    sys.path.append(UTILS_DIR)

from flow_manager import FlowManager  # noqa: E402
from advanced_nlp import advanced_nlp  # noqa: E402

APP_VERSION = "2.0.0"
app = FastAPI(title="Train IVR System", version=APP_VERSION)
SERVER_START_TIME = datetime.now()

_cors = os.environ.get("CORS_ORIGINS", "*").strip()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if _cors in ("", "*") else [o.strip() for o in _cors.split(",") if o.strip()],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory session storage (fast path); the signed token is the portable copy.
sessions: Dict[str, Dict[str, Any]] = {}
SESSION_TTL = timedelta(hours=2)
MAX_INPUT_CHARS = 500

flow_manager = FlowManager()


def reload_flows():
    flow_manager.reload_flows()


# --------------------------------------------------------------------------
# Signed session tokens
# --------------------------------------------------------------------------
def _secret() -> bytes:
    explicit = os.environ.get("SESSION_SECRET")
    if explicit:
        return explicit.encode()
    # Derive from another deployment secret if present, so production tokens
    # are not signed with a public value. Falls back to a dev constant.
    seed = os.environ.get("GEMINI_API_KEY") or "ivr-modern-local-dev-secret"
    return hashlib.sha256(("ivr-session-v1:" + seed).encode()).digest()


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def encode_session(session: Dict[str, Any]) -> str:
    payload = _b64e(zlib.compress(json.dumps(session, separators=(",", ":")).encode(), 9))
    sig = _b64e(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def decode_session(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token or token.count(".") != 1 or len(token) > 200_000:
        return None
    payload, sig = token.split(".")
    expected = _b64e(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest())
    # Compare bytes: compare_digest raises TypeError on non-ASCII text, which was a 500 error
    if not hmac.compare_digest(sig.encode(), expected.encode()):
        return None
    try:
        return json.loads(zlib.decompress(_b64d(payload)).decode())
    except Exception:
        return None


def prune_sessions():
    cutoff = datetime.now() - SESSION_TTL
    for sid in [s for s, v in sessions.items() if datetime.fromisoformat(v["started_at"]) < cutoff]:
        sessions.pop(sid, None)


def load_session(session_id: str, token: Optional[str]) -> Dict[str, Any]:
    """Return the freshest copy of a session: memory or the signed token, whichever is newer."""
    memory = sessions.get(session_id)
    restored = decode_session(token)
    if restored and restored.get("session_id") == session_id:
        if not memory or restored.get("rev", 0) >= memory.get("rev", 0):
            sessions[session_id] = restored
            return restored
    if memory:
        return memory
    raise HTTPException(status_code=404, detail="Session not found")


# --------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------
class IVRStartRequest(BaseModel):
    client_hour: Optional[int] = None  # caller's local hour (0-23) for the greeting


class IVRInputRequest(BaseModel):
    session_id: str
    input: str
    session_token: Optional[str] = None


class IVREndRequest(BaseModel):
    session_id: str
    session_token: Optional[str] = None


class IVRResponse(BaseModel):
    session_id: str
    message: str
    state: str
    options: Optional[Dict[str, str]] = None
    is_end: bool = False
    # v2 additions (all optional, older clients can ignore them)
    session_token: Optional[str] = None
    flow: Optional[str] = None
    flow_name: Optional[str] = None
    expects: Optional[str] = None
    input_mode: Optional[str] = None
    digits: Optional[int] = None
    card: Optional[Dict[str, Any]] = None
    bookings: List[Dict[str, Any]] = []
    engine: Optional[str] = None


def get_greeting(hour: Optional[int] = None) -> str:
    if hour is None or not 0 <= hour <= 23:
        hour = datetime.now().hour
    if 5 <= hour < 12:
        return "Good morning"
    if 12 <= hour < 17:
        return "Good afternoon"
    if 17 <= hour < 21:
        return "Good evening"
    return "Hello"


def build_response(session: Dict[str, Any], message: str, state: str,
                   options: Optional[Dict[str, str]], is_end: bool, engine: Optional[str] = None) -> IVRResponse:
    card = session.pop("_card", None)
    session.pop("_engine", None)
    meta = flow_manager.describe_state(session["current_flow"], session["current_state"])
    session["rev"] = session.get("rev", 0) + 1
    return IVRResponse(
        session_id=session["session_id"],
        message=message,
        state=state,
        options=options or {},
        is_end=is_end,
        session_token=encode_session(session),
        card=card,
        bookings=session["data"].get("user_bookings", []),
        engine=engine,
        **meta,
    )


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
@app.get("/")
def root():
    return {
        "message": "Train IVR System API",
        "version": APP_VERSION,
        "endpoints": {
            "/health": "Server health status",
            "/api/ivr/start": "Start new IVR session",
            "/api/ivr/input": "Process user input",
            "/api/ivr/end": "End IVR session",
            "/api/flows": "Get available flows"
        }
    }


@app.get("/health")
def health():
    uptime = (datetime.now() - SERVER_START_TIME).total_seconds()
    return {
        "status": "healthy",
        "version": APP_VERSION,
        "uptime_seconds": uptime,
        "active_sessions": len(sessions),
        "gemini_active": advanced_nlp.is_gemini_active(),
        "gemini_status": __import__("advanced_nlp").GEMINI_STATUS,
        "flows_loaded": len(flow_manager.flows_cache),
    }


@app.post("/api/ivr/start", response_model=IVRResponse)
def start_ivr(request: Optional[IVRStartRequest] = None):
    prune_sessions()
    session_id = str(uuid.uuid4())
    greeting = get_greeting(request.client_hour if request else None)

    session = {
        "session_id": session_id,
        "started_at": datetime.now().isoformat(),
        "current_flow": "train_main",
        "current_state": "main_menu",
        "history": [],
        "data": {},
        "rev": 0,
    }
    sessions[session_id] = session

    main_menu = flow_manager.get_flow("train_main").get("states", {}).get("main_menu", {})
    welcome = f"{greeting}! Thank you for calling the Train Enquiry System. "
    full_message = welcome + (main_menu.get("message") or
                              "Press 1 for Booking, Press 2 for Status, Press 3 for Schedule.")
    session["history"].append({"type": "system", "message": full_message, "timestamp": datetime.now().isoformat()})

    return build_response(session, full_message, "main_menu", main_menu.get("options", {}), False)


@app.post("/api/ivr/input", response_model=IVRResponse)
def process_input(request: IVRInputRequest):
    # Sync endpoint on purpose: FastAPI runs it in a worker thread, so a slow
    # Gemini call never blocks the event loop for other callers.
    session = load_session(request.session_id, request.session_token)
    raw_input = request.input.strip()[:MAX_INPUT_CHARS]
    user_input = raw_input.lower()

    session["history"].append({"type": "user", "message": raw_input, "timestamp": datetime.now().isoformat()})

    # Spoken keypad choices ("two", "press 5", "star") behave exactly like DTMF.
    spoken_digit = advanced_nlp.to_keypad_digit(user_input)
    if spoken_digit is not None:
        user_input = spoken_digit
    is_keypad = len(user_input) == 1 and user_input in "0123456789*#"

    current_flow = flow_manager.get_flow(session["current_flow"])
    current_state = session["current_state"]

    try:
        next_state, response_message, options, is_end = flow_manager.process_input(
            current_flow, current_state, user_input, is_keypad, session
        )
    except Exception as e:
        print("Error:", e)
        response_message = "Something went wrong. Please try again."
        next_state, options, is_end = current_state, {}, False

    if next_state.startswith("flow:"):
        target_flow_name = next_state.split(":", 1)[1]
        existing_msg = response_message
        next_state, sub_msg, sub_opts, sub_end = flow_manager.handle_subflow_transition(
            target_flow_name, session, raw_input if not is_keypad else user_input
        )
        response_message = existing_msg if existing_msg and existing_msg.strip() else sub_msg
        options, is_end = sub_opts, sub_end
    else:
        session["current_state"] = next_state

    session["history"].append({"type": "system", "message": response_message, "timestamp": datetime.now().isoformat()})
    engine = "keypad" if is_keypad else session.pop("_engine", "local")
    return build_response(session, response_message, next_state, options, is_end, engine)


@app.post("/api/ivr/end")
def end_ivr(request: IVREndRequest):
    session = load_session(request.session_id, request.session_token)
    ended_at = datetime.now()
    session["ended_at"] = ended_at.isoformat()

    started_at = datetime.fromisoformat(session["started_at"])
    duration_seconds = round((ended_at - started_at).total_seconds(), 2)
    total_exchanges = len([h for h in session.get("history", []) if h.get("type") == "user"])

    summary = {
        "session_id": request.session_id,
        "started_at": session["started_at"],
        "ended_at": session["ended_at"],
        "duration_seconds": duration_seconds,
        "total_exchanges": total_exchanges,
        "transcript": session["history"],
        "collected_data": session["data"]
    }

    try:
        logs_dir = os.path.join(BASE_DIR, "logs")
        try:
            os.makedirs(logs_dir, exist_ok=True)
        except OSError:
            logs_dir = os.path.join("/tmp", "logs")
            os.makedirs(logs_dir, exist_ok=True)
        with open(os.path.join(logs_dir, f"call_{request.session_id}.json"), "w") as f:
            json.dump(summary, f, indent=2)
    except Exception as e:
        print(f"Log save error: {e}")

    sessions.pop(request.session_id, None)
    return {"message": "Call ended successfully", "summary": summary}


@app.get("/api/flows")
def get_flows():
    return {
        "available_flows": list(flow_manager.flows_cache.keys()),
        "flows": flow_manager.list_flows(),
    }


@app.get("/api/session/{session_id}")
def get_session(session_id: str):
    if session_id not in sessions:
        raise HTTPException(status_code=404, detail="Session not found")
    return sessions[session_id]


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
