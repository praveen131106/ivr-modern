"""
Conversation-level regression tests (v2).

Each test drives the real FastAPI app through full caller journeys and pins
down a behaviour that was previously broken or newly added.
"""

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.main import app

client = TestClient(app)


class Call:
    """Tiny helper that behaves like the browser: it always sends the latest token."""

    def __init__(self, hour=None):
        body = {} if hour is None else {"client_hour": hour}
        self.start = client.post("/api/ivr/start", json=body).json()
        self.sid = self.start["session_id"]
        self.token = self.start["session_token"]

    def say(self, text):
        r = client.post("/api/ivr/input", json={"session_id": self.sid, "input": text, "session_token": self.token})
        assert r.status_code == 200, r.text
        body = r.json()
        self.token = body["session_token"]
        return body

    def end(self):
        return client.post("/api/ivr/end", json={"session_id": self.sid, "session_token": self.token}).json()


# ---------------------------------------------------------------- greetings
@pytest.mark.parametrize("hour,expected", [(8, "Good morning"), (14, "Good afternoon"), (19, "Good evening"), (23, "Hello")])
def test_greeting_uses_caller_local_hour(hour, expected):
    assert Call(hour).start["message"].startswith(expected)


@pytest.mark.parametrize("utterance", [
    "which trains go between hyderabad and vizag",
    "this is about my booking status",
    "great, what is the fare for 12009",
])
def test_words_containing_hi_or_great_are_not_greetings(utterance):
    assert "Hello! I'm doing great" not in Call().say(utterance)["message"]
    assert "very kind of you" not in Call().say(utterance)["message"]


def test_real_greeting_still_answered():
    assert "Hello" in Call().say("hi there")["message"]


# ------------------------------------------------------------ intent scoring
def test_cancel_my_ticket_goes_to_cancellation_not_pnr():
    r = Call().say("cancel my ticket")
    assert r["flow"] == "cancellation"


def test_spoken_number_word_acts_like_keypad():
    r = Call().say("press two")
    assert r["flow"] == "status" and r["state"] == "collect_train_number"


# --------------------------------------------------------- field validation
def test_single_keypad_digit_is_not_a_train_number():
    c = Call()
    c.say("1")
    c.say("1")
    r = c.say("2")
    assert r["state"] == "collect_train_number"
    assert "5-digit" in r["message"]
    assert r["bookings"] == []


def test_star_inside_subflow_returns_to_main_menu_without_saving_star():
    c = Call()
    c.say("4")  # cancellation -> collect_pnr
    r = c.say("*")
    assert r["state"] == "main_menu" and r["flow"] == "train_main"
    assert "cancelled" not in r["message"].lower()


def test_zero_inside_subflow_repeats_prompt():
    c = Call()
    c.say("5")
    r = c.say("0")
    assert r["state"] == "collect_pnr" and "PNR" in r["message"]


def test_seat_and_fare_keypad_classes_are_named():
    c = Call()
    for k in ["6", "12718", "tomorrow"]:
        c.say(k)
    r = c.say("2")
    assert "AC 3 Tier" in r["message"] and "18 seats available" in r["message"]
    c2 = Call()
    for k in ["7", "12345", "Delhi to Howrah"]:
        c2.say(k)
    r2 = c2.say("4")
    assert "First AC" in r2["message"] and "₹4,650" in r2["message"]


def test_confirm_menu_accepts_any_main_menu_number():
    c = Call()
    c.say("#")
    r = c.say("3")
    assert r["flow"] == "schedule"


# ------------------------------------------------------------- UI metadata
def test_digit_entry_metadata_for_pnr():
    r = Call().say("5")
    assert r["input_mode"] == "digits" and r["expects"] == "pnr" and r["digits"] == 10


def test_booking_card_and_wallet():
    c = Call()
    r = c.say("book AC 3 tier on godavari express")
    assert r["card"]["type"] == "booking"
    assert r["card"]["train_class"] == "AC 3 Tier"
    assert r["card"]["fare"] == 1250
    assert len(r["bookings"]) == 1 and r["bookings"][0]["status"] == "CONFIRMED"


def test_pnr_status_knows_own_booking_then_cancellation_updates_it():
    c = Call()
    pnr = c.say("book sleeper on rajdhani")["card"]["pnr"]
    status = c.say(f"pnr status {pnr}")
    assert status["card"]["status"] == "Confirmed" and "Rajdhani" in status["message"]
    cancel = c.say(f"cancel ticket {pnr}")
    assert cancel["card"]["type"] == "cancellation" and cancel["card"]["refund"] == 750
    assert cancel["bookings"][0]["status"] == "CANCELLED"
    again = c.say(f"cancel {pnr}")
    assert "already cancelled" in again["message"]


def test_unknown_pnr_is_deterministic():
    a = Call().say("pnr 1234567890")["message"]
    b = Call().say("pnr 1234567890")["message"]
    assert a == b


def test_trains_between_one_shot():
    r = Call().say("trains from Hyderabad to Visakhapatnam")
    assert r["card"]["type"] == "trains" and r["card"]["from"] == "Hyderabad"


def test_agent_flow_ends_call():
    r = Call().say("9")
    assert r["is_end"] is True and r["card"]["type"] == "agent"


# ----------------------------------------------------- serverless sessions
def test_session_survives_instance_loss_via_signed_token():
    c = Call()
    c.say("1")  # booking -> select_class
    main.sessions.clear()  # simulate the next request landing on a fresh serverless instance
    r = c.say("2")
    assert r["state"] == "collect_train_number"
    main.sessions.clear()
    r = c.say("12718")
    assert r["card"]["type"] == "booking"
    main.sessions.clear()
    summary = c.end()["summary"]
    assert summary["total_exchanges"] == 3


def test_stale_memory_copy_loses_to_newer_token():
    c = Call()
    c.say("1")
    stale = dict(main.sessions[c.sid])
    c.say("2")  # advances to collect_train_number
    main.sessions[c.sid] = stale  # another instance holds an old copy
    r = c.say("12009")
    assert r["card"]["type"] == "booking"


def test_tampered_token_is_rejected():
    c = Call()
    main.sessions.clear()
    bad = c.token[:-3] + ("AAA" if not c.token.endswith("AAA") else "BBB")
    r = client.post("/api/ivr/input", json={"session_id": c.sid, "input": "1", "session_token": bad})
    assert r.status_code == 404


def test_non_ascii_token_is_rejected_not_a_server_error():
    c = Call()
    main.sessions.clear()
    r = client.post("/api/ivr/input", json={"session_id": c.sid, "input": "1", "session_token": "abc.é"})
    assert r.status_code == 404


def test_flows_endpoint_lists_all_ten_flows():
    body = client.get("/api/flows").json()
    assert len(body["available_flows"]) == 10


# ------------------------------------------------------ Gemini fallback path
class _FakeModels:
    def __init__(self, reply=None, boom=False):
        self.reply, self.boom, self.calls = reply, boom, 0

    def generate_content(self, **kwargs):
        self.calls += 1
        if self.boom:
            raise RuntimeError("network down")
        return type("R", (), {"text": self.reply})()


@pytest.fixture
def fake_gemini(monkeypatch):
    import sys
    # The module may be loaded under two names (package path and flat utils path).
    mods = [m for name, m in sys.modules.items() if name in ("advanced_nlp", "backend.utils.advanced_nlp")]

    def install(reply=None, boom=False):
        models = _FakeModels(reply, boom)
        client = type("C", (), {"models": models})()
        types = type("T", (), {"GenerateContentConfig": staticmethod(lambda **k: k)})
        for mod in mods:
            monkeypatch.setattr(mod, "GEMINI_CLIENT", client)
            monkeypatch.setattr(mod, "GEMINI_TYPES", types)
        return models
    return install


def test_gemini_only_consulted_when_local_engine_unsure(fake_gemini):
    models = fake_gemini('{"target": "flow:booking", "confidence": 0.9, "intent": "booking"}')
    assert Call().say("book a ticket")["flow"] == "booking"
    assert models.calls == 0  # local engine was confident
    r = Call().say("I need to get to Mumbai tomorrow")
    assert models.calls == 1 and r["flow"] == "booking" and r["engine"] == "gemini"


def test_gemini_invalid_target_or_error_falls_back_safely(fake_gemini):
    fake_gemini('{"target": "rm -rf", "confidence": 0.99}')
    assert Call().say("I need to get to Mumbai tomorrow")["state"] == "main_menu"
    fake_gemini(boom=True)
    assert Call().say("I need to get to Mumbai tomorrow")["state"] == "main_menu"


def test_gemini_retired_model_is_replaced_automatically(monkeypatch):
    import sys
    mods = [m for name, m in sys.modules.items() if name in ("advanced_nlp", "backend.utils.advanced_nlp")]

    class Models:
        def __init__(self):
            self.used = []

        def generate_content(self, model, contents, config):
            self.used.append(model)
            if model == "gemini-2.5-flash":
                raise RuntimeError("404 NOT_FOUND. This model is no longer available to new users")
            return type("R", (), {"text": '{"target": "flow:booking", "confidence": 0.9}'})()

        def list(self):
            M = lambda n: type("M", (), {"name": n, "supported_actions": ["generateContent"]})()
            return [M("models/gemini-2.5-flash"), M("models/gemini-3.0-flash"), M("models/gemini-3.0-pro")]

    models = Models()
    client = type("C", (), {"models": models})()
    types = type("T", (), {"GenerateContentConfig": staticmethod(lambda **k: k)})
    for mod in mods:
        monkeypatch.setattr(mod, "GEMINI_CLIENT", client)
        monkeypatch.setattr(mod, "GEMINI_TYPES", types)
        monkeypatch.setitem(mod.GEMINI_STATUS, "model", "gemini-2.5-flash")
    r = Call().say("I need to get to Mumbai tomorrow")
    assert r["flow"] == "booking" and r["engine"] == "gemini"
    assert models.used == ["gemini-2.5-flash", "gemini-3.0-flash"]
