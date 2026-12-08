"""
Flow Manager Module

Manages IVR flow navigation and state transitions based on JSON flow definitions.
Supports both keypad (DTMF) input and natural language for navigation.

Key Features:
- Dynamic flow loading from JSON files (the conversation is data, not code)
- State machine with per-state keypad maps, speech patterns and actions
- Slot filling: 1-shot answers when the caller gives everything at once
- Global navigation: '*' / "main menu" / "repeat" work from any state
- Field-aware validation (a single keypad digit is never a train number)
- Structured "cards" for rich UI rendering alongside the spoken message
"""

import json
import os
import re
import random
import sys
from typing import Dict, Any, Tuple, Optional, List

try:
    from .advanced_nlp import advanced_nlp
    from .train_data import (
        TRAINS, KEYPAD_CLASS_MAPS, resolve_train, train_display,
        normalize_class, format_inr, SLEEPER,
    )
except ImportError:  # imported with backend/utils on sys.path
    current_dir = os.path.dirname(os.path.abspath(__file__))
    if current_dir not in sys.path:
        sys.path.append(current_dir)
    from advanced_nlp import advanced_nlp
    from train_data import (
        TRAINS, KEYPAD_CLASS_MAPS, resolve_train, train_display,
        normalize_class, format_inr, SLEEPER,
    )

FlowResult = Tuple[str, str, Optional[Dict[str, str]], bool]

FLOW_FILES = [
    "train_main", "booking", "status", "schedule", "cancellation", "agent",
    "pnr_status", "seat_availability", "fare_enquiry", "train_between_stations",
]

# Fields the caller must provide as digits (keypad buffering on the UI).
DIGIT_FIELDS = {"train_number": 5, "pnr": 10}
# Fields answered by choosing a numbered option.
CHOICE_FIELDS = {"train_class", "class"}

NAV_MAIN_MENU = re.compile(r"\b(main menu|go back|start over|back to menu|return to menu|home menu)\b")
NAV_REPEAT = re.compile(r"\b(repeat( that| please| again)?|say (that )?again|come again|pardon)\b")


class FlowManager:
    """Manages IVR flow navigation and state transitions"""

    def __init__(self, flows_dir: str = None):
        if flows_dir is None:
            current_dir = os.path.dirname(os.path.abspath(__file__))
            self.flows_dir = os.path.join(os.path.dirname(current_dir), "flows")
        else:
            self.flows_dir = flows_dir
        self.flows_cache: Dict[str, Dict[str, Any]] = {}
        self._load_all_flows()

    # ----------------------------------------------------------- flow loading
    def _load_all_flows(self):
        """Load all JSON flow files into cache"""
        for flow_name in FLOW_FILES:
            flow_path = os.path.join(self.flows_dir, f"{flow_name}.json")
            try:
                with open(flow_path, "r", encoding="utf-8") as f:
                    self.flows_cache[flow_name] = json.load(f)
            except FileNotFoundError:
                print(f"Warning: Flow file {flow_name}.json not found")
            except json.JSONDecodeError as e:
                print(f"Error loading {flow_name}.json: {e}")

    def reload_flows(self):
        """Reload all flows from disk (useful for hot-reloading)"""
        self._load_all_flows()

    def get_flow(self, flow_name: str) -> Dict[str, Any]:
        """Get a flow by name"""
        return self.flows_cache.get(flow_name, {})

    def list_flows(self) -> List[Dict[str, str]]:
        return [
            {"id": name, "name": flow.get("name", name), "description": flow.get("description", "")}
            for name, flow in self.flows_cache.items()
        ]

    # ------------------------------------------------------------ introspection
    def describe_state(self, flow_name: str, state_name: str) -> Dict[str, Any]:
        """What input the given state expects -> lets the UI adapt (keypad buffer, chips...)."""
        flow = self.get_flow(flow_name)
        state = flow.get("states", {}).get(state_name, {})
        field = state.get("actions", {}).get("collect_data", {}).get("field")
        if field in DIGIT_FIELDS:
            mode = "digits"
        elif field in CHOICE_FIELDS:
            mode = "choice"
        elif field:
            mode = "text"
        else:
            mode = "menu"
        return {
            "flow": flow_name,
            "flow_name": flow.get("name", flow_name),
            "expects": field,
            "input_mode": mode,
            "digits": DIGIT_FIELDS.get(field),
        }

    def _main_menu_result(self, session: Dict[str, Any], message: str) -> FlowResult:
        session["current_flow"] = "train_main"
        session["current_state"] = "main_menu"
        options = self.get_flow("train_main").get("states", {}).get("main_menu", {}).get("options", {})
        return ("main_menu", message, options, False)

    def _flow_fields(self, flow: Dict[str, Any]) -> List[str]:
        fields = []
        for state in flow.get("states", {}).values():
            field = state.get("actions", {}).get("collect_data", {}).get("field")
            if field:
                fields.append(field)
        return fields

    # -------------------------------------------------------- subflow entry
    def handle_subflow_transition(self, target_flow_name: str, session: Dict[str, Any], user_input: str) -> FlowResult:
        """Enter a subflow, filling as many slots as possible from the utterance that triggered it."""
        target_flow = self.get_flow(target_flow_name)
        if not target_flow:
            return self._main_menu_result(session, "Requested flow not found. Returning to main menu.")

        initial_state = target_flow.get("initial_state", "main_menu")
        session["current_flow"] = target_flow_name
        session["current_state"] = initial_state
        data = session["data"]

        if target_flow_name == "train_main":
            state = target_flow.get("states", {}).get(initial_state, {})
            return (initial_state, state.get("message", ""), state.get("options", {}), False)

        # Every visit to a flow starts with clean slots (no stale train/class from earlier).
        for field in self._flow_fields(target_flow):
            data.pop(field, None)

        raw = (user_input or "").strip()
        clean = raw.lower()
        is_menu_key = len(clean) == 1 and clean in "0123456789*#"
        train = None if is_menu_key else advanced_nlp.extract_train_number(raw)
        pnr = None if is_menu_key else advanced_nlp.extract_pnr(raw)
        cls = None if is_menu_key else advanced_nlp.extract_class_from_speech(raw)

        if target_flow_name == "booking":
            generic = {"book", "booking", "ticket", "book ticket", "book a ticket", "i want to book a ticket",
                       "book another ticket", "book another train", "another ticket", "another train"}
            if clean in generic:
                cls, train = None, None
            if cls:
                data["train_class"] = normalize_class(cls)
            if train:
                data["train_number"] = train
            if data.get("train_class") and data.get("train_number"):
                msg = self._generate_dynamic_response("booking_confirmation", session, raw)
                return self._main_menu_result(session, msg)
            if data.get("train_class"):
                session["current_state"] = "collect_train_number"
                msg = (f"Perfect! I've selected {data['train_class']} class. Now, please enter or tell me "
                       f"the train number or train name you'd like to book.")
                return ("collect_train_number", msg, {}, False)
            if data.get("train_number"):
                session["current_state"] = "select_class"
                msg = (f"Great! I'd be happy to help you book a ticket for {train_display(data['train_number'])}. "
                       f"Which class would you like? Press 1 for Sleeper, Press 2 for AC 3 Tier, or Press 3 for Tatkal.")
                options = target_flow.get("states", {}).get("select_class", {}).get("options", {})
                return ("select_class", msg, options, False)

        one_shot_train = {
            "status": "train_status",
            "schedule": "train_schedule",
            "seat_availability": "seat_availability_response",
            "fare_enquiry": "fare_response",
        }
        if target_flow_name in one_shot_train and train:
            data["train_number"] = train
            if cls:
                data["class"] = normalize_class(cls)
            msg = self._generate_dynamic_response(one_shot_train[target_flow_name], session, raw)
            return self._main_menu_result(session, msg)

        one_shot_pnr = {"pnr_status": "pnr_status_response", "cancellation": "cancellation_confirmation"}
        if target_flow_name in one_shot_pnr and pnr:
            data["pnr"] = pnr
            msg = self._generate_dynamic_response(one_shot_pnr[target_flow_name], session, raw)
            return self._main_menu_result(session, msg)

        if target_flow_name == "train_between_stations":
            src, dst = advanced_nlp.extract_stations(raw)
            if src and dst:
                data["source_station"], data["destination_station"] = src, dst
                msg = self._generate_dynamic_response("trains_between_stations_response", session, raw)
                return self._main_menu_result(session, msg)

        # No slots in the utterance: play the flow's opening prompt.
        state_data = target_flow.get("states", {}).get(initial_state, {})
        actions = state_data.get("actions", {})
        if "dynamic_response" in actions:
            # e.g. agent flow: the opening state immediately produces a response.
            msg = self._generate_dynamic_response(actions["dynamic_response"].get("function", ""), session, raw)
            return (initial_state, msg or state_data.get("message", ""), state_data.get("options", {}),
                    state_data.get("is_end", False))
        msg = state_data.get("message", f"Welcome to {target_flow_name} service.")
        return (initial_state, msg, state_data.get("options", {}), state_data.get("is_end", False))

    # ------------------------------------------------------- state execution
    def _execute_transition(self, flow: Dict[str, Any], target_state: str, session: Dict[str, Any], user_input: str) -> FlowResult:
        """Execute a state transition and resolve dynamic responses"""
        if target_state.startswith("flow:"):
            return (target_state, "", {}, False)

        # Booking completes as soon as both slots are known.
        if flow.get("name") == self.get_flow("booking").get("name"):
            if session["data"].get("train_class") and session["data"].get("train_number"):
                if target_state in ["collect_train_number", "select_class", "confirm_booking"]:
                    target_state = "confirm_booking"

        states = flow.get("states", {})
        if target_state not in states:
            return ("flow:train_main", "Returning to main menu.", {}, False)

        state_data = states[target_state]
        actions = state_data.get("actions", {})

        if "dynamic_response" in actions:
            func_name = actions["dynamic_response"].get("function", "")
            message = self._generate_dynamic_response(func_name, session, user_input)
            next_s = actions["dynamic_response"].get("next_state", "main_menu")
            if next_s.startswith("flow:"):
                return (next_s, message, {}, False)
            if next_s == "main_menu" and flow.get("name") != self.get_flow("train_main").get("name"):
                return ("flow:train_main", message, {}, False)
            if next_s in states:
                ns_data = states[next_s]
                return (next_s, message, ns_data.get("options", {}), ns_data.get("is_end", False))
            return ("main_menu", message, {}, False)

        return (target_state, state_data.get("message", ""), state_data.get("options", {}), state_data.get("is_end", False))

    def _collect(self, flow_id: str, field: str, user_input: str, is_keypad: bool) -> Optional[str]:
        """Validate/extract a value for `field`. Returns None when the input is not a valid value."""
        if is_keypad:
            if field in CHOICE_FIELDS:
                return KEYPAD_CLASS_MAPS.get(flow_id, KEYPAD_CLASS_MAPS["booking"]).get(user_input)
            return None  # one key press is never a train number, PNR, date or station

        if field == "train_class":
            cls = advanced_nlp.extract_class_from_speech(user_input)
            return normalize_class(cls) if cls else None
        if field == "class":
            digit = advanced_nlp.to_keypad_digit(user_input)
            if digit:
                return KEYPAD_CLASS_MAPS.get(flow_id, {}).get(digit)
            cls = advanced_nlp.extract_class_from_speech(user_input)
            return normalize_class(cls) if cls else None
        if field == "train_number":
            return advanced_nlp.extract_train_number(user_input)
        if field == "pnr":
            return advanced_nlp.extract_pnr(user_input)
        # Free text (stations, dates): tidy it up.
        value = re.sub(r"\s+", " ", user_input).strip(" .,!?")
        return value.title() if value else None

    def process_input(self, flow: Dict[str, Any], current_state: str, user_input: str,
                      is_keypad: bool, session: Dict[str, Any]) -> FlowResult:
        """
        Process user input and return (next_state, message, options, is_end).
        """
        flow_id = session.get("current_flow", "train_main")
        states = flow.get("states", {})
        in_main = flow_id == "train_main"

        # Secondary main-menu states behave like the main menu itself.
        if in_main and current_state in ("repeat_menu", "confirm_action") and not (is_keypad and user_input == "#"):
            current_state = "main_menu"
            session["current_state"] = "main_menu"
        state_data = states.get(current_state, {})
        collect = state_data.get("actions", {}).get("collect_data")
        text = user_input.lower().strip()

        # ---- 1. Global navigation (works from every state)
        if not in_main:
            if (is_keypad and text == "*") or (not is_keypad and NAV_MAIN_MENU.search(text)):
                return ("flow:train_main", "No problem, returning to the main menu. "
                        + self.get_flow("train_main").get("states", {}).get("main_menu", {}).get("message", ""), {}, False)
            if (is_keypad and text == "0") or (not is_keypad and NAV_REPEAT.search(text)):
                return (current_state, state_data.get("message") or "Let me repeat that.", state_data.get("options", {}), False)
        elif not is_keypad and NAV_REPEAT.search(text):
            return self._execute_transition(flow, "repeat_menu", session, user_input)

        target_state = None

        # ---- 2. Keypad (DTMF)
        if is_keypad:
            if collect:
                value = self._collect(flow_id, collect.get("field", ""), text, True)
                if value is not None:
                    session["data"][collect["field"]] = value
                    target_state = collect.get("next_state", "")
            else:
                target_state = state_data.get("keypad_map", {}).get(text) or state_data.get("transitions", {}).get(text)

        # ---- 3. Speech / typed text
        else:
            session["_engine"] = "local"
            if collect:
                field = collect.get("field", "")
                structured = field in DIGIT_FIELDS or field in CHOICE_FIELDS
                if not structured:
                    # Free text slot: allow switching intent ("actually, check PNR status").
                    local_target, _, score = advanced_nlp._local_intent(text)
                    if local_target and local_target.startswith("flow:") and score > 1.05:
                        return self._execute_transition(flow, local_target, session, user_input)
                value = self._collect(flow_id, field, user_input, False)
                if value:
                    session["data"][field] = value
                    target_state = collect.get("next_state", "")

            if not target_state:
                nlp_result = advanced_nlp.extract_intent(user_input, current_state)
                if nlp_result and nlp_result.get("engine"):
                    session["_engine"] = nlp_result["engine"]
                if nlp_result and nlp_result.get("type") == "greeting":
                    reply = nlp_result.get("response", "Hello! How can I help you?")
                    if collect:
                        reply += " " + (state_data.get("message") or "")
                    return (current_state, reply.strip(), state_data.get("options", {}), False)
                if nlp_result and nlp_result.get("target") and nlp_result.get("confidence", 0.0) > 0.7:
                    target_state = nlp_result["target"]
                    if target_state == "main_menu" and in_main:
                        target_state = "main_menu"
                    if target_state == "repeat_menu" and not in_main:
                        return (current_state, state_data.get("message", ""), state_data.get("options", {}), False)

            if not target_state:
                for k, t in state_data.get("keywords", {}).items():
                    if k in text:
                        target_state = t
                        break
            if not target_state:
                speech_patterns = state_data.get("speech_patterns", {})
                for p, t in speech_patterns.items():
                    if re.search(r"\b" + re.escape(p) + r"\b", text):
                        target_state = t
                        break
                if not target_state:
                    for p, t in speech_patterns.items():
                        if len(p) > 3 and advanced_nlp.similarity(text, p) > 0.6:
                            target_state = t
                            break

        # ---- 4. Transition
        if target_state:
            return self._execute_transition(flow, target_state, session, user_input)

        # ---- 5. Graceful recovery
        if current_state == "main_menu":
            invalid_msg = ("I'm sorry, I didn't quite catch that. No worries! Let me help you: You can say things like "
                           "'book a ticket', 'check train status', 'schedule', 'cancel ticket', 'PNR status', "
                           "'seat availability', 'fare enquiry', 'trains between stations', or 'speak to agent'. "
                           "Or you can press any number from 0 to 9 on the keypad. What would you like to do?")
        else:
            invalid_msg = state_data.get("invalid_input_message",
                                         "I didn't quite understand that. Could you please try again? You can also say "
                                         "'main menu' or press star to return to the main menu.")
            if collect:
                field = collect.get("field", "")
                if field == "train_number":
                    invalid_msg += " Please provide a 5-digit train number, or a train name like Godavari Express."
                elif field == "pnr":
                    invalid_msg += " Please provide your 10-digit PNR number. On the keypad, type the digits and press hash."
                elif field in CHOICE_FIELDS:
                    choices = KEYPAD_CLASS_MAPS.get(flow_id, KEYPAD_CLASS_MAPS["booking"])
                    listed = ", ".join(f"press {k} for {v}" for k, v in choices.items())
                    invalid_msg += f" You can say the class name, or {listed}."
                elif field in ("source_station", "destination_station"):
                    invalid_msg += " Please say the station name, for example Hyderabad."
                elif field == "travel_date":
                    invalid_msg += " Please say a date like tomorrow, or type it as DD-MM-YYYY."
        return (current_state, invalid_msg, state_data.get("options", {}), False)

    # ------------------------------------------------------ dynamic answers
    def _set_card(self, session: Dict[str, Any], card: Dict[str, Any]):
        session["_card"] = card

    def _generate_dynamic_response(self, function_name: str, session: Dict[str, Any], user_input: str) -> str:
        """Generate the answer for a completed enquiry and attach a structured card for the UI"""
        data = session.setdefault("data", {})

        if function_name == "train_status":
            raw = str(data.get("train_number") or "12718")
            number = resolve_train(raw)
            if number:
                t = TRAINS[number]
                self._set_card(session, {"type": "status", "train": number, "name": t["name"], "delay": t["delay"],
                                         "from": t["from"], "to": t["to"]})
                return t["status_text"]
            self._set_card(session, {"type": "status", "train": raw, "name": "", "delay": 0})
            return f"Train {raw} is currently running on schedule. No major delays reported."

        if function_name == "train_schedule":
            raw = str(data.get("train_number") or "12718")
            number = resolve_train(raw)
            if number:
                t = TRAINS[number]
                self._set_card(session, {"type": "schedule", "train": number, "name": t["name"], "from": t["from"],
                                         "to": t["to"], "dep": t["dep"], "arr": t["arr"], "duration": t["duration"]})
                return (f"Perfect! Train {raw} {t['name']} runs between {t['from']} and {t['to']}. Departs at {t['dep']} "
                        f"and arrives at {t['arr']}. Total journey time is {t['duration']}. "
                        f"Is there anything else you'd like to know?")
            self._set_card(session, {"type": "schedule", "train": raw, "name": "", "from": "Origin", "to": "Destination",
                                     "dep": "8:00 AM", "arr": "5:00 PM", "duration": "9 hours"})
            return (f"Train {raw} departs at 8:00 AM and arrives at 5:00 PM (journey duration: 9 hours). "
                    f"Is there anything else I can assist you with?")

        if function_name == "booking_confirmation":
            train_class = normalize_class(data.get("train_class") or SLEEPER)
            raw = str(data.get("train_number") or "12718")
            number = resolve_train(raw)
            display = train_display(raw)
            fare = TRAINS[number]["fares"].get(train_class, 650) if number else random.randint(450, 1850)
            pnr = str(random.randint(1000000000, 9999999999))
            booking = {
                "pnr": pnr,
                "train_display": display,
                "train_number": number or raw,
                "train_class": train_class,
                "status": "CONFIRMED",
                "fare": fare,
                "coach": ("S" if train_class in (SLEEPER, "Tatkal") else "B") + str(random.randint(1, 9)),
                "berth": random.randint(1, 72),
            }
            if number:
                t = TRAINS[number]
                booking.update({"from": t["from"], "to": t["to"], "dep": t["dep"], "arr": t["arr"]})
            data.setdefault("user_bookings", []).append(booking)
            data["last_booked_pnr"] = pnr
            data.pop("train_class", None)
            data.pop("train_number", None)
            self._set_card(session, {"type": "booking", **booking})
            return (f"Excellent! Your booking has been confirmed successfully. You have booked a {train_class} class "
                    f"ticket on {display}. Your generated PNR number is {pnr}. Your fare is {format_inr(fare)}. "
                    f"This booking has been saved to your account. Is there anything else I can help you with?")

        if function_name == "cancellation_confirmation":
            bookings = data.get("user_bookings", [])
            active = [b for b in bookings if b.get("status") == "CONFIRMED"]
            pnr_input = str(data.get("pnr") or "")
            text = (user_input or "").lower()
            match = None
            for b in active:
                if (pnr_input and b["pnr"] == pnr_input) or b["pnr"] in text or b["train_display"].lower() in text:
                    match = b
                    break
            if match is None and not pnr_input and active:
                match = active[-1]
            if match is None and pnr_input:
                already = next((b for b in bookings if b["pnr"] == pnr_input and b.get("status") == "CANCELLED"), None)
                if already:
                    self._set_card(session, {"type": "cancellation", "pnr": pnr_input, "train": already["train_display"],
                                             "refund": 0, "note": "Already cancelled"})
                    return f"The ticket with PNR {pnr_input} was already cancelled earlier. Is there anything else I can help you with?"
            if match:
                match["status"] = "CANCELLED"
                refund = match.get("fare", 0)
                self._set_card(session, {"type": "cancellation", "pnr": match["pnr"], "train": match["train_display"],
                                         "refund": refund})
                return (f"I have successfully cancelled your booking for {match['train_display']} with PNR {match['pnr']}. "
                        f"Your full refund of {format_inr(refund)} has been initiated back to your original payment method. "
                        f"Thank you for using our train enquiry system!")
            rng = random.Random(pnr_input or "0")
            refund = rng.randint(500, 1500)
            pnr_display = pnr_input or "on file"
            self._set_card(session, {"type": "cancellation", "pnr": pnr_display, "train": "", "refund": refund})
            return (f"I've successfully cancelled your ticket with PNR {pnr_display}. Your refund of {format_inr(refund)} "
                    f"will be processed within 3-5 business days. Is there anything else I can assist you with?")

        if function_name == "connect_agent":
            self._set_card(session, {"type": "agent"})
            return ("I'm connecting you to one of our customer support agents. Please hold for just a moment, "
                    "and someone will be with you shortly.")

        if function_name == "pnr_status_response":
            pnr = str(data.get("pnr") or user_input)
            own = next((b for b in data.get("user_bookings", []) if b["pnr"] == pnr), None)
            if own:
                status = "Confirmed" if own["status"] == "CONFIRMED" else "Cancelled"
                self._set_card(session, {"type": "pnr", "pnr": pnr, "status": status, "train": own["train_display"],
                                         "class": own["train_class"], "coach": own.get("coach", ""),
                                         "berth": own.get("berth", "")})
                if status == "Cancelled":
                    return (f"Thank you for your PNR {pnr}. This ticket on {own['train_display']} has been cancelled "
                            f"and the refund was initiated. Is there anything else I can help you with?")
                return (f"Thank you for your PNR {pnr}. Your ticket status is Confirmed on {own['train_display']}, "
                        f"{own['train_class']} class, Coach {own.get('coach')}, Berth {own.get('berth')}. "
                        f"Is there anything else I can help you with?")
            # Unknown PNR: deterministic mock (the same PNR always gives the same answer).
            rng = random.Random(pnr)
            status = rng.choice(["Confirmed", "Waiting List (WL-3)", "Reservation Against Cancellation (RAC-5)"])
            berth = rng.choice(["Lower Berth", "Middle Berth", "Upper Berth", "Side Lower"])
            coach = f"B{rng.randint(1, 8)}"
            self._set_card(session, {"type": "pnr", "pnr": pnr, "status": status, "train": "", "class": "",
                                     "coach": coach, "berth": berth})
            return (f"Thank you for your PNR {pnr}. Your ticket status is {status}. Assigned: {berth}, Coach {coach}. "
                    f"Is there anything else I can help you with?")

        if function_name == "seat_availability_response":
            raw = str(data.get("train_number") or "12718")
            train_class = normalize_class(data.get("class") or SLEEPER)
            travel_date = data.get("travel_date") or "Tomorrow"
            number = resolve_train(raw)
            seats = TRAINS[number]["seats"].get(train_class, 25) if number else 30
            if seats is None:
                availability = f"no {train_class} seats, as this train runs only AC and Tatkal coaches"
            elif seats == 0:
                availability = "No seats available, waiting list open"
            else:
                availability = f"{seats} seats available"
            self._set_card(session, {"type": "seats", "train": number or raw, "name": TRAINS[number]["name"] if number else "",
                                     "date": travel_date, "class": train_class, "seats": seats})
            return (f"Great! I've checked seat availability for Train {raw} on {travel_date} in {train_class} class: "
                    f"{availability}. Would you like to proceed with booking?")

        if function_name == "fare_response":
            raw = str(data.get("train_number") or "12718")
            train_class = normalize_class(data.get("class") or SLEEPER)
            number = resolve_train(raw)
            fare = TRAINS[number]["fares"].get(train_class, 650) if number else 650
            stations = data.get("stations")
            self._set_card(session, {"type": "fare", "train": number or raw, "name": TRAINS[number]["name"] if number else "",
                                     "class": train_class, "fare": fare, "route": stations or ""})
            route = f" for {stations}" if stations else ""
            return (f"The total fare for Train {raw}{route} in {train_class} class is {format_inr(fare)}. "
                    f"This includes reservation charges. Would you like to book now?")

        if function_name == "trains_between_stations_response":
            source = data.get("source_station") or "Hyderabad"
            destination = data.get("destination_station") or "Visakhapatnam"
            listing = [{"number": n, "name": t["name"], "dep": t["dep"]} for n, t in TRAINS.items()]
            self._set_card(session, {"type": "trains", "from": source, "to": destination, "trains": listing})
            spoken = ", ".join(f"{i}) {t['number']} {t['name']} ({t['dep']})" for i, t in enumerate(listing, 1))
            return (f"I found {len(listing)} daily trains between {source} and {destination}: {spoken}. "
                    f"Which train would you like to book or check details for?")

        return "I'm processing your request. Please give me a moment..."

    def _follow_transition(self, target: str, states: Dict[str, Any], session: Dict[str, Any]) -> FlowResult:
        """Follow a transition to a target state or flow (kept for backwards compatibility)"""
        return self._execute_transition({"states": states, "name": ""}, target, session, "")
