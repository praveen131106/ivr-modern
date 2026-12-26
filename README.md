# 🚂 Conversational IVR Modernization — Train Enquiry System

[![Vercel Live Demo](https://img.shields.io/badge/Vercel-Live%20Demo-000000.svg?logo=vercel&logoColor=white)](https://ivr-modern.vercel.app/)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE.md)
[![Tests: Passing](https://img.shields.io/badge/Tests-39%2F39%20Passed-success.svg)](#-testing)

A **Conversational IVR Modernization** prototype, built during the Infosys Springboard virtual internship and designed to transform traditional DTMF (keypad-only) telephony IVR systems into an AI-driven, speech-enabled conversational assistant for train enquiry and passenger support services.

---

## 🌐 Live Application & API

- 🚀 **Live Web Simulator**: [https://ivr-modern.vercel.app/](https://ivr-modern.vercel.app/)
- 🟢 **Backend Health Endpoint**: [https://ivr-modern.vercel.app/health](https://ivr-modern.vercel.app/health)
- 📊 **Flows API Endpoint**: [https://ivr-modern.vercel.app/api/flows](https://ivr-modern.vercel.app/api/flows)

---

> Train, fare, seat and PNR data is a **realistic mock**: no live railway API is connected, and bookings are not real.

## 📸 Screenshots

**Desktop: one-sentence booking.** "Book AC 3 tier on Godavari Express" is understood in one go and returns a boarding pass.

![Booking confirmed with a boarding-pass card](docs/screenshots/02-booking-boarding-pass.png)

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/01-home.png" alt="Start screen"><br><sub><b>Start screen:</b> speak, type, or dial</sub></td>
    <td width="50%"><img src="docs/screenshots/03-keypad-pnr-entry.png" alt="Keypad PNR entry"><br><sub><b>Classic keypad:</b> dial a 10-digit PNR, <code>#</code> to send; ticket wallet on the right</sub></td>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/screenshots/04-status-and-routes.png" alt="Live status and trains between stations"><br><sub><b>Live status and route search:</b> tap any train in the list to book it</sub></td>
  </tr>
</table>

**Mobile:** one pane at a time, switched with the bottom tab bar.

<p>
  <img src="docs/screenshots/05-mobile-line.png" alt="Mobile conversation" width="30%">
  &nbsp;<img src="docs/screenshots/06-mobile-keypad.png" alt="Mobile keypad" width="30%">
  &nbsp;<img src="docs/screenshots/07-mobile-board.png" alt="Mobile departure board" width="30%">
</p>

---

## 🌟 Overview & Problem Solved

Traditional Interactive Voice Response (IVR) systems rely heavily on rigid touch-tone keypads (DTMF) and deep nested branching. Callers often struggle with long voice prompts, rigid navigation paths, and lack of flexibility.

This project **modernizes legacy IVR architectures** by introducing:
1. **Dual Interaction Model**: Seamlessly handles keypad (DTMF 0-9, *, #), direct text queries, and natural speech inputs.
2. **Intent Recognition & Gemini AI**: Uses Google Gemini AI (`google-genai` SDK) with pattern-matching fallback, fuzzy string distance scoring, and entity extraction to understand complex user queries.
3. **Dynamic State-Machine Engine**: JSON-driven flow transitions supporting over 10 distinct railway enquiry services with automatic state recovery and context collection.
4. **"Signal Box" Web Console (v2 UI)**: A railway-signal-box themed, fully responsive console: animated voice orb, split-flap departure board, DTMF keypad with real tones and digit buffering, boarding-pass result cards, ticket wallet, Web Speech API (STT & TTS with barge-in) and JSON/TXT transcript export.

---

## ✨ Key Features

- 🎙️ **Speech & Voice Control**: Native Web Speech API integration for speech-to-text (STT) and text-to-speech (TTS) with speech interruption support.
- 💬 **Interactive Chat Input**: Text bar allowing users to type directly to the voice assistant alongside speech and keypad controls.
- 🔢 **Keypad (DTMF) Simulation**: Full phone keypad (0–9, *, #) with instant state transitions.
- 🧠 **Google Gemini AI Integration**: Recognizes user intent, extracts 5-digit train numbers, 10-digit PNRs, and travel classes.
- 🔄 **10+ Modular Enquiry Flows**:
  - 🎟️ Ticket Booking & Class Selection
  - 📍 Live Train Running Status
  - 🕒 Train Schedules & Timings
  - ❌ Ticket Cancellation & Refund Calculation
  - 🔍 PNR Status Lookup
  - 💺 Seat Availability Engine
  - 💰 Fare Calculation Enquiry
  - 🚉 Trains Between Stations Search
  - 🎧 Customer Support Agent Handoff
- 📊 **Session & Call Logging**: In-memory session handling with persistent JSON call transcript generation (`backend/logs/` or `/tmp/logs`).
- 🧪 **Automated Test Suite**: Pytest tests for FastAPI endpoints, health checks, and state transitions.

---

## 🖥️ The Signal Box UI (v2)

| Area | What it does |
|------|--------------|
| **Handset** (left) | Animated voice orb (reacts to listening / speaking / thinking), split-flap call timer, hands-free toggle with live captions, DTMF keypad with real dual-tone sounds. When the IVR asks for a PNR or train number the keypad switches to **digit-entry mode**: dial the digits, `#` sends, `*` erases (auto-sends when complete). |
| **Live line** (centre) | The conversation as a journey track. Every answer can carry a **result card**: boarding pass (booking), cancelled pass with refund, live-status route line, timetable, seat meter, fare, PNR status, clickable train list. Context-aware suggestion chips change with what the IVR is waiting for. |
| **Departure board** (right) | Split-flap "Now serving" board showing the active service, the live keypad menu (click any row to press it), and a **ticket wallet** of tickets booked on the call. |
| **Responsive** | Three columns on desktop, two on tablet, and a tabbed single-pane layout (Keypad / Line / Board) on phones. |

Fonts are self-hosted (`frontend/fonts`, SIL OFL), so the UI has no third-party runtime dependencies.

## 🔐 Serverless-safe sessions

Vercel runs the API as short-lived serverless instances that do not share memory. Every response therefore carries a signed `session_token` (zlib-compressed session JSON + HMAC-SHA256). The browser sends it back with each turn and the backend restores the conversation if the instance has no (or an older) copy. Set `SESSION_SECRET` in the Vercel project for an explicit signing key; otherwise one is derived from the deployment's existing secrets.

---

## 🚀 Deployment Guide (Vercel, Netlify & Docker)

### 🔹 Option 1: Full-Stack Deployment on Vercel (Live)
Both the FastAPI backend and HTML/JS frontend are deployed together on Vercel using `vercel.json` and `api/index.py`.

- **Live Site**: [https://ivr-modern.vercel.app/](https://ivr-modern.vercel.app/)
- **Vercel Build Stack**: `@vercel/python` (FastAPI Serverless API) + `@vercel/static` (Web UI).

---

### 🔹 Option 2: Frontend Deployment on Netlify
The repository includes a pre-configured `netlify.toml`.

1. Log in to [Netlify](https://app.netlify.com/).
2. Click **Add new site** → **Import an existing project** → Connect `praveen131106/ivr-modern`.
3. Set **Publish directory** to `frontend` and click **Deploy**.

---

### 🔹 Option 3: Backend API Container Deployment
Using Docker:
```bash
docker build -t ivr-backend .
docker run -p 8000:8000 -e GEMINI_API_KEY="your_api_key" ivr-backend
```

---

## 🧪 Testing

Run all unit tests:
```bash
python -m pytest -v
```

The suite has **39 tests**: API endpoints, flow manager unit tests, and `test_conversations.py`, which drives full caller journeys (1-shot booking, keypad validation, `*`/`0` navigation, PNR/cancellation linkage, signed-token session restore across simulated serverless instances, tamper rejection, Gemini fallback with a mocked client).

```
39 passed
```

---

## 📄 License

This project is open-source under the [MIT License](LICENSE.md).

## 👤 Author

**Praveen**
- GitHub: [@praveen131106](https://github.com/praveen131106)
- Repository: [ivr-modern](https://github.com/praveen131106/ivr-modern)
- Live Deployment: [https://ivr-modern.vercel.app/](https://ivr-modern.vercel.app/)
