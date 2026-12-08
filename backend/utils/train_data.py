"""
Train Catalog — single source of truth for the demo railway dataset.

Every dynamic IVR response (status, schedule, seats, fare, booking display
names) reads from this module, so adding a train means editing one place.
The data is a realistic mock: there is no live railway API behind it.
"""

from typing import Any, Dict, Optional

# Canonical class names used everywhere in the system.
SLEEPER = "Sleeper"
AC3 = "AC 3 Tier"
AC2 = "AC 2 Tier"
FIRST_AC = "First AC"
TATKAL = "Tatkal"

TRAINS: Dict[str, Dict[str, Any]] = {
    "12718": {
        "name": "Godavari Express",
        "from": "Visakhapatnam", "to": "Hyderabad",
        "dep": "8:45 AM", "arr": "5:30 PM", "duration": "8 hours 45 minutes",
        "delay": 0,
        "status_text": "Great news! Train 12718 Godavari Express is running exactly on schedule.",
        "seats": {SLEEPER: 45, AC3: 18, AC2: 9, FIRST_AC: 4, TATKAL: 8},
        "fares": {SLEEPER: 480, AC3: 1250, AC2: 1780, FIRST_AC: 2950, TATKAL: 1450},
    },
    "17018": {
        "name": "Secunderabad Express",
        "from": "Secunderabad", "to": "Vijayawada",
        "dep": "6:00 AM", "arr": "2:15 PM", "duration": "8 hours 15 minutes",
        "delay": 10,
        "status_text": "I've checked, and Train 17018 Secunderabad Express is running approximately 10 minutes behind schedule.",
        "seats": {SLEEPER: 28, AC3: 14, AC2: 6, FIRST_AC: 0, TATKAL: 5},
        "fares": {SLEEPER: 420, AC3: 1180, AC2: 1690, FIRST_AC: 2780, TATKAL: 1380},
    },
    "12009": {
        "name": "Shatabdi Express",
        "from": "Mumbai Central", "to": "Ahmedabad",
        "dep": "7:30 AM", "arr": "1:45 PM", "duration": "6 hours 15 minutes",
        "delay": 15,
        "status_text": "Train 12009 Shatabdi Express is currently running 15 minutes late, expected to arrive on schedule at destination.",
        "seats": {SLEEPER: None, AC3: 32, AC2: 16, FIRST_AC: 6, TATKAL: 12},
        "fares": {SLEEPER: 550, AC3: 1450, AC2: 1990, FIRST_AC: 3200, TATKAL: 1650},
    },
    "12345": {
        "name": "Rajdhani Express",
        "from": "New Delhi", "to": "Howrah",
        "dep": "10:00 AM", "arr": "6:30 PM", "duration": "8 hours 30 minutes",
        "delay": 0,
        "status_text": "Train 12345 Rajdhani Express is running on time and approaching its next station on schedule.",
        "seats": {SLEEPER: None, AC3: 22, AC2: 11, FIRST_AC: 3, TATKAL: 6},
        "fares": {SLEEPER: 750, AC3: 2100, AC2: 2900, FIRST_AC: 4650, TATKAL: 2450},
    },
}

# Spoken / typed train names that resolve to a train number.
TRAIN_NAME_TO_NUMBER: Dict[str, str] = {
    "godavari": "12718",
    "secunderabad": "17018",
    "shatabdi": "12009",
    "rajdhani": "12345",
    "charminar": "12760",
    "duronto": "12285",
    "garib rath": "12739",
    "vande bharat": "20701",
    "gautami": "12737",
    "falaknuma": "12703",
    "konark": "11019",
    "coromandel": "12841",
}

# Keypad digit -> class, per flow (each flow reads its own menu aloud).
KEYPAD_CLASS_MAPS: Dict[str, Dict[str, str]] = {
    "booking": {"1": SLEEPER, "2": AC3, "3": TATKAL},
    "seat_availability": {"1": SLEEPER, "2": AC3, "3": AC2},
    "fare_enquiry": {"1": SLEEPER, "2": AC3, "3": AC2, "4": FIRST_AC},
}


def resolve_train(value: Optional[str]) -> Optional[str]:
    """Return a catalog train number for a number or a spoken name, else None."""
    if not value:
        return None
    key = str(value).strip().lower()
    if key in TRAINS:
        return key
    for name, number in TRAIN_NAME_TO_NUMBER.items():
        if name in key and number in TRAINS:
            return number
    return None


def train_display(value: Optional[str]) -> str:
    """Human readable train label, e.g. '12718 Godavari Express'."""
    number = resolve_train(value)
    if number:
        return f"{number} {TRAINS[number]['name']}"
    return f"Train {value}" if value else "Train"


def normalize_class(value: Optional[str]) -> str:
    """Map any class spelling (AC, ac 3 tier, sleeper...) to a canonical name."""
    if not value:
        return SLEEPER
    v = str(value).strip().lower()
    if "tatkal" in v:
        return TATKAL
    if "first" in v or v in ("1a", "1ac"):
        return FIRST_AC
    if "sleep" in v:
        return SLEEPER
    if "2" in v or "two" in v or "second" in v:
        return AC2
    if "ac" in v or "3" in v or "three" in v or "tier" in v:
        return AC3
    if "sleep" in v:
        return SLEEPER
    return str(value).strip().title()


def format_inr(amount: int) -> str:
    """Format an integer amount in Indian Rupee style: 1250 -> '₹1,250'."""
    return f"₹{amount:,}"
