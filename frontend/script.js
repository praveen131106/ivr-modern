/**
 * Signal Box — Conversational Train Enquiry IVR (frontend controller)
 *
 * Responsibilities
 *  - Call lifecycle (start / input / end) against the FastAPI backend
 *  - Request queue so every turn carries the latest signed session token
 *  - Three input channels: voice (Web Speech API), text, DTMF keypad
 *  - Digit-entry buffering for PNR / train numbers (like a real IVR: type, then #)
 *  - Text-to-speech with barge-in and self-echo filtering
 *  - Rich result cards, departure-board menu, ticket wallet, transcript export
 *
 * Author: Praveen (Conversational IVR Modernization Framework)
 */
(() => {
  "use strict";

  // ------------------------------------------------------------------ config
  const isLocal = ["localhost", "127.0.0.1", ""].includes(location.hostname) || location.protocol === "file:";
  const API = window.IVR_API_URL || (isLocal && location.port !== "8000" ? "http://127.0.0.1:8000" : "");

  const FLAP_NAMES = {
    train_main: "MAIN MENU", booking: "BOOKING", status: "LIVE STATUS", schedule: "TIMETABLE",
    cancellation: "CANCELLATION", pnr_status: "PNR STATUS", seat_availability: "SEATS",
    fare_enquiry: "FARE", train_between_stations: "ROUTES", agent: "AGENT",
  };
  const EXPECTS_LABEL = {
    train_number: "train number", pnr: "10-digit PNR", train_class: "travel class", class: "travel class",
    travel_date: "travel date", source_station: "from station", destination_station: "to station", stations: "route",
  };
  const SAMPLE_TRAINS = [
    ["12718", "Godavari Exp"], ["17018", "Secunderabad Exp"], ["12009", "Shatabdi Exp"], ["12345", "Rajdhani Exp"],
  ];
  const STATIONS = ["Hyderabad", "Visakhapatnam", "Secunderabad", "New Delhi", "Mumbai Central", "Howrah"];

  // ------------------------------------------------------------------- state
  const S = {
    sessionId: null, token: null, starting: null, queue: Promise.resolve(),
    call: "idle", startedAt: 0, timer: null, history: [], summary: null, turns: 0,
    meta: { flow: null, input_mode: "menu", expects: null, digits: null },
    options: {}, bookings: [], digitBuf: "", pendingEnd: false,
    voiceOn: false, listening: false, speaking: false, lastUtter: "",
    micPaused: false, echoGuardUntil: 0, resumeTimer: null, currentUtter: null, ttsWatchdog: null,
    ttsOn: localStorage.getItem("ivr.tts") !== "off",
    recog: null, micStream: null, analyser: null, audioCtx: null, voice: null,
  };

  // --------------------------------------------------------------------- dom
  const $ = (id) => document.getElementById(id);
  const el = {
    app: $("app"), orb: $("orb"), callBtn: $("callBtn"), callLabel: $("callLabel"), callBtnMini: $("callBtnMini"),
    miniLabel: $("miniLabel"), timer: $("callTimer"), status: $("callStatus"), micBtn: $("micBtn"), micLabel: $("micLabel"),
    caption: $("liveCaption"), micAlert: $("micAlert"), hostName: $("hostName"), digitEntry: $("digitEntry"),
    digitLabel: $("digitLabel"), digitSlots: $("digitSlots"), keypad: $("keypad"), stream: $("stream"), hero: $("hero"),
    journeyTitle: $("journeyTitle"), exportTxt: $("exportTxt"), exportJson: $("exportJson"), clearBtn: $("clearBtn"),
    suggestions: $("suggestions"), composer: $("composer"), textInput: $("textInput"), composerMic: $("composerMic"),
    flapFlow: $("flapFlow"), flapState: $("flapState"), expectsTag: $("expectsTag"), menuBoard: $("menuBoard"),
    wallet: $("wallet"), walletCount: $("walletCount"), sessionIdEl: $("sessionId"), turnCount: $("turnCount"),
    boardClock: $("boardClock"), engineText: $("engineText"), engineLamp: $("engineLamp"), latency: $("latencyChip"),
    ttsToggle: $("ttsToggle"), toasts: $("toasts"), tabBadge: $("tabBadge"), canvas: $("waveCanvas"),
  };

  /** Tiny element builder: h("div", {class: "x"}, "text", child). Text is always escaped. */
  function h(tag, props, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "style") node.setAttribute("style", v);
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) {
      if (kid == null || kid === false) continue;
      node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return node;
  }
  const nowTime = () => new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const inr = (n) => "₹" + Number(n || 0).toLocaleString("en-IN");

  function toast(text, kind = "") {
    const t = h("div", { class: `toast ${kind}` }, text);
    el.toasts.append(t);
    setTimeout(() => t.remove(), 4200);
  }

  // ===================================================================== API
  async function api(path, body) {
    const t0 = performance.now();
    const res = await fetch(API + path, {
      method: body === undefined ? "GET" : "POST",
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const ms = Math.round(performance.now() - t0);
    el.latency.textContent = `${ms} ms`;
    if (!res.ok) {
      const err = new Error(`HTTP ${res.status}`);
      err.status = res.status;
      throw err;
    }
    const data = await res.json();
    data._ms = ms;
    return data;
  }

  async function checkHealth() {
    try {
      const d = await api("/health");
      el.engineLamp.className = "lamp " + (d.gemini_active ? "ai" : "ok");
      el.engineText.textContent = d.gemini_active ? "Local NLP + Gemini" : "Local NLP engine";
    } catch {
      el.engineLamp.className = "lamp bad";
      el.engineText.textContent = "Server offline";
    }
  }

  // ============================================================ call state
  function setCall(state) {
    S.call = state;
    el.app.dataset.call = state;
    const live = state === "live" || state === "connecting";
    el.callLabel.textContent = live ? "End call" : "Start call";
    el.callBtn.setAttribute("aria-label", live ? "End call" : "Start call");
    el.miniLabel.textContent = live ? "End" : "Call";
    el.status.textContent = { idle: "Line idle", connecting: "Connecting…", live: "On call", ended: "Call ended" }[state];
    if (!live) setOrb(S.voiceOn ? "listening" : "idle");
  }

  function startTimer() {
    S.startedAt = Date.now();
    clearInterval(S.timer);
    const spans = el.timer.querySelectorAll("span");
    S.timer = setInterval(() => {
      const s = Math.floor((Date.now() - S.startedAt) / 1000);
      const txt = String(Math.min(99, Math.floor(s / 60))).padStart(2, "0") + String(s % 60).padStart(2, "0");
      txt.split("").forEach((c, i) => { if (spans[i].textContent !== c) spans[i].textContent = c; });
    }, 250);
  }
  function stopTimer(reset) {
    clearInterval(S.timer);
    if (reset) el.timer.querySelectorAll("span").forEach((s) => (s.textContent = "0"));
  }

  function startCall() {
    if (S.sessionId) return Promise.resolve();
    if (S.starting) return S.starting;
    S.starting = (async () => {
      setCall("connecting");
      resetConversation();
      try {
        const data = await api("/api/ivr/start", { client_hour: new Date().getHours() });
        S.sessionId = data.session_id;
        S.token = data.session_token;
        S.summary = null;
        S.turns = 0;
        S.bookings = [];
        setCall("live");
        startTimer();
        el.sessionIdEl.textContent = S.sessionId.slice(0, 8);
        el.exportJson.disabled = el.exportTxt.disabled = false;
        addSystem(data);
        applyResponse(data);
        speak(data.message);
        if (localStorage.getItem("ivr.voice") !== "off" && SpeechRec && !S.voiceOn) enableVoice(true);
      } catch (e) {
        setCall("idle");
        addNote("Couldn't reach the IVR server. Check that the backend is running" + (API ? ` at ${API}` : "") + ".");
        toast("Couldn't start the call — server unreachable", "err");
        throw e;
      } finally {
        S.starting = null;
      }
    })();
    return S.starting;
  }

  async function endCall(reason) {
    if (!S.sessionId) return;
    const sid = S.sessionId, token = S.token;
    S.sessionId = null;
    S.pendingEnd = false;
    stopSpeaking();
    stopTimer(false);
    setCall("ended");
    try {
      const d = await api("/api/ivr/end", { session_id: sid, session_token: token });
      S.summary = d.summary;
      const secs = Math.round(d.summary.duration_seconds);
      addNote(`${reason || "Call ended"} · ${Math.floor(secs / 60)}m ${secs % 60}s · ${d.summary.total_exchanges} turns. Transcript ready to download.`);
    } catch {
      addNote(`${reason || "Call ended"}.`);
    }
    S.meta = { flow: null, input_mode: "menu" };
    renderBoardIdle();
    renderDigitEntry();
    renderSuggestions();
    setTimeout(() => { if (S.call === "ended") setCall("idle"); }, 2500);
  }

  /** Every user turn goes through this queue so tokens chain in order. */
  function send(text, kind = "text") {
    const value = String(text).trim();
    if (!value) return;
    S.queue = S.queue.then(() => doSend(value, kind)).catch(() => {});
    return S.queue;
  }

  async function doSend(value, kind, retried = false) {
    if (!S.sessionId) {
      try { await startCall(); } catch { return; }
    }
    stopSpeaking();
    if (!retried) addUser(value, kind);
    const typing = addThinking();
    setOrb("thinking");
    try {
      const data = await api("/api/ivr/input", { session_id: S.sessionId, input: value, session_token: S.token });
      typing.remove();
      S.token = data.session_token;
      S.turns += 1;
      addSystem(data);
      applyResponse(data);
      speak(data.message);
      if (data.is_end) {
        S.pendingEnd = true;
        const wait = !S.ttsOn || !("speechSynthesis" in window) ? 3500 : 15000; // safety net if TTS never reports "end"
        const sid = S.sessionId;
        setTimeout(() => { if (S.pendingEnd && S.sessionId === sid) endCall("Transferred to agent"); }, wait);
      }
    } catch (e) {
      typing.remove();
      if (e.status === 404 && !retried) {
        // Session expired on the server and no valid token: open a fresh line and retry once.
        toast("Line dropped — reconnecting…");
        S.sessionId = null;
        try { await startCall(); return doSend(value, kind, true); } catch { return; }
      }
      addNote("That didn't go through — the server couldn't be reached. Please try again.");
      toast("Network problem — message not delivered", "err");
    } finally {
      if (!S.speaking) setOrb(S.voiceOn ? "listening" : "idle");
    }
  }

  // ================================================================= render
  function resetConversation() {
    el.hero.remove();
    el.stream.replaceChildren(h("div", { class: "track", id: "track" }));
    S.history = [];
  }
  const track = () => $("track") || (resetConversation(), $("track"));

  function scrollDown() {
    requestAnimationFrame(() => (el.stream.scrollTop = el.stream.scrollHeight));
  }

  function addUser(text, kind) {
    const label = { voice: "voice", keypad: "keypad", text: "typed", tap: "tap" }[kind] || "typed";
    const isKey = kind === "keypad";
    track().append(h("div", { class: "msg usr" },
      h("div", { class: "msg-meta" }, h("span", { class: "who" }, "You"), h("span", {}, nowTime()), h("span", { class: "tag" }, label)),
      h("div", { class: `msg-body${isKey ? " keypress" : ""}` }, isKey ? `⌗ ${text}` : text)));
    S.history.push({ type: "user", channel: label, message: text, timestamp: new Date().toISOString() });
    scrollDown();
  }

  function addSystem(data) {
    const meta = [h("span", { class: "who" }, "IVR"), h("span", {}, nowTime())];
    if (data.engine) meta.push(h("span", { class: "tag" }, data.engine));
    if (data._ms != null) meta.push(h("span", {}, `${data._ms} ms`));
    const node = h("div", { class: "msg sys" }, h("div", { class: "msg-meta" }, meta), h("div", { class: "msg-body" }, data.message));
    if (data.card) {
      const card = renderCard(data.card);
      if (card) node.append(card);
    }
    track().append(node);
    S.history.push({ type: "system", message: data.message, card: data.card || undefined, timestamp: new Date().toISOString() });
    scrollDown();
  }

  function addNote(text) {
    track().append(h("div", { class: "msg note" }, h("div", { class: "msg-body" }, text)));
    scrollDown();
  }

  function addThinking() {
    const n = h("div", { class: "msg sys" }, h("div", { class: "msg-meta" }, h("span", { class: "who" }, "IVR")),
      h("div", { class: "thinking", "aria-label": "IVR is thinking" }, h("i"), h("i"), h("i")));
    track().append(n);
    scrollDown();
    return n;
  }

  // ---------------------------------------------------------------- cards
  function routeLine(progress, label) {
    const pct = Math.max(4, Math.min(96, progress));
    return h("div", { class: "route-line" },
      h("div", { class: "fill", style: `width:${pct}%` }),
      h("span", { class: "train", style: `left:${pct}%`, "aria-hidden": "true" }, "🚆"),
      label ? h("span", { class: "dur" }, label) : null);
  }

  function boardingPass(b, cancelled) {
    return h("div", { class: `card pass${cancelled ? " cancelled" : ""}` },
      h("div", { class: "pass-main" },
        h("span", { class: "card-label" }, "Boarding pass · " + (b.train_class || "")),
        h("div", { class: "pass-train" }, b.train_display || b.train || ""),
        b.from ? h("div", { class: "pass-route" },
          h("div", {}, h("b", {}, b.from), h("small", {}, b.dep || "")),
          h("span", { class: "arrow" }),
          h("div", {}, h("b", {}, b.to), h("small", {}, b.arr || ""))) : null,
        h("div", { class: "pass-grid" },
          h("div", {}, h("span", { class: "card-label" }, "Coach"), h("b", {}, b.coach || "—")),
          h("div", {}, h("span", { class: "card-label" }, "Berth"), h("b", {}, b.berth || "—")),
          h("div", {}, h("span", { class: "card-label" }, "Class"), h("b", {}, b.train_class || "—"))),
        h("span", { class: `stamp ${cancelled ? "bad" : "ok"}` }, cancelled ? "CANCELLED" : "CONFIRMED")),
      h("div", { class: "pass-stub" },
        h("div", {}, h("span", { class: "card-label" }, "PNR"), h("div", { class: "pass-pnr" }, b.pnr)),
        h("div", {}, h("span", { class: "card-label" }, cancelled ? "Refund" : "Fare"), h("div", { class: "pass-fare" }, inr(b.fare ?? b.refund)),
          h("div", { class: "barcode", "aria-hidden": "true" }))));
  }

  function renderCard(c) {
    switch (c.type) {
      case "booking":
        return boardingPass(c, false);

      case "cancellation": {
        const b = S.bookings.find((x) => x.pnr === c.pnr);
        if (b) return boardingPass({ ...b, refund: c.refund }, true);
        return h("div", { class: "card card-dark" },
          h("div", { class: "card-row" }, h("span", { class: "card-label" }, "Cancellation · PNR " + c.pnr),
            h("span", { class: "badge bad" }, c.note || "Cancelled")),
          h("div", { class: "card-big", style: "margin-top:8px" }, inr(c.refund)),
          h("div", { style: "color:var(--text-2);font-size:13px" }, c.refund ? "Refund initiated · 3–5 business days" : "No further refund due"));
      }

      case "status": {
        const late = Number(c.delay || 0);
        const progress = 30 + ((new Date().getHours() * 60 + new Date().getMinutes()) % 50);
        return h("div", { class: "card card-dark" },
          h("div", { class: "card-row" },
            h("div", {}, h("span", { class: "card-label" }, "Live running status"), h("div", { class: "card-big" }, c.train),
              h("div", { style: "color:var(--text-2)" }, c.name || "")),
            h("span", { class: `badge ${late ? "warn" : "ok"}` }, late ? `+${late} min late` : "On time")),
          c.from ? h("div", { class: "route" },
            h("div", { class: "stn" }, h("b", {}, c.from.slice(0, 3).toUpperCase()), h("span", {}, c.from)),
            routeLine(progress, "en route"),
            h("div", { class: "stn end" }, h("b", {}, c.to.slice(0, 3).toUpperCase()), h("span", {}, c.to))) : null);
      }

      case "schedule":
        return h("div", { class: "card card-dark" },
          h("div", { class: "card-row" },
            h("div", {}, h("span", { class: "card-label" }, "Timetable"), h("div", { style: "font-weight:700;font-size:17px" }, `${c.train} ${c.name || ""}`)),
            h("span", { class: "badge ok" }, "Daily")),
          h("div", { class: "route" },
            h("div", { class: "stn" }, h("b", {}, c.dep), h("span", {}, c.from)),
            routeLine(100, c.duration),
            h("div", { class: "stn end" }, h("b", {}, c.arr), h("span", {}, c.to))));

      case "seats": {
        const n = c.seats;
        const cls = n == null || n === 0 ? "none" : n < 12 ? "low" : "";
        const pct = n == null ? 100 : Math.min(100, (n / 50) * 100) || 100;
        return h("div", { class: "card card-dark" },
          h("div", { class: "card-row" },
            h("div", {}, h("span", { class: "card-label" }, `Seats · ${c.class} · ${c.date}`),
              h("div", { class: "card-big" }, n == null ? "N/A" : n === 0 ? "WL" : n),
              h("div", { style: "color:var(--text-2)" }, `${c.train} ${c.name || ""}`)),
            h("span", { class: `badge ${cls === "none" ? "bad" : cls === "low" ? "warn" : "ok"}` },
              n == null ? "Class not offered" : n === 0 ? "Waitlist" : n < 12 ? "Filling fast" : "Available")),
          h("div", { class: `meter ${cls}` }, h("i", { style: `width:${pct}%` })));
      }

      case "fare":
        return h("div", { class: "card card-dark" },
          h("div", { class: "card-row" },
            h("div", {}, h("span", { class: "card-label" }, `Fare · ${c.class}`), h("div", { class: "card-big", style: "color:var(--amber)" }, inr(c.fare)),
              h("div", { style: "color:var(--text-2)" }, `${c.train} ${c.name || ""}${c.route ? " · " + c.route : ""}`)),
            h("button", { class: "ghost-btn", onclick: () => send(`book ${c.class} on ${c.train}`, "tap") }, "Book this")));

      case "pnr": {
        const st = String(c.status || "");
        const kind = st.startsWith("Confirmed") ? "ok" : st.startsWith("Cancel") ? "bad" : "warn";
        return h("div", { class: "card card-dark" },
          h("div", { class: "card-row" },
            h("div", {}, h("span", { class: "card-label" }, "PNR enquiry"), h("div", { class: "card-big" }, c.pnr)),
            h("span", { class: `badge ${kind}` }, st)),
          h("div", { class: "pass-grid", style: "color:var(--text)" },
            h("div", {}, h("span", { class: "card-label" }, "Train"), h("b", {}, c.train || "—")),
            h("div", {}, h("span", { class: "card-label" }, "Coach"), h("b", {}, c.coach || "—")),
            h("div", {}, h("span", { class: "card-label" }, "Berth"), h("b", {}, c.berth || "—"))));
      }

      case "trains":
        return h("div", { class: "card card-dark" },
          h("span", { class: "card-label" }, `${c.from} → ${c.to} · tap a train to book`),
          h("ul", { class: "train-list" }, c.trains.map((t) =>
            h("li", {}, h("button", { onclick: () => send(t.number, "tap") },
              h("span", { class: "no" }, t.number), h("span", {}, t.name), h("span", { class: "t" }, t.dep))))));

      case "agent":
        return h("div", { class: "card card-dark agent-hold" },
          h("div", { class: "bars", "aria-hidden": "true" }, h("i"), h("i"), h("i"), h("i")),
          h("div", {}, h("b", {}, "Transferring to a support agent"), h("div", { style: "color:var(--text-2);font-size:13px" }, "Please hold · the simulator ends the call here")));
    }
    return null;
  }

  // ------------------------------------------------- board / meta updates
  function applyResponse(d) {
    S.meta = { flow: d.flow, flow_name: d.flow_name, input_mode: d.input_mode, expects: d.expects, digits: d.digits };
    S.options = d.options || {};
    S.bookings = d.bookings || [];
    S.digitBuf = "";
    el.journeyTitle.textContent = d.flow === "train_main" ? "Main concourse" : (d.flow_name || "On the line");
    setFlap(FLAP_NAMES[d.flow] || "ON CALL");
    el.flapState.textContent = d.flow === "train_main" ? "Choose a service" : (d.expects ? "Waiting for you" : "Answered");
    el.expectsTag.hidden = !d.expects;
    el.expectsTag.textContent = d.expects ? "needs " + (EXPECTS_LABEL[d.expects] || d.expects) : "";
    el.turnCount.textContent = S.turns;
    renderMenu();
    renderWallet();
    renderDigitEntry();
    renderSuggestions();
  }

  function renderMenu() {
    const entries = Object.entries(S.options);
    const order = (k) => (k === "0" ? 10 : k === "*" ? 11 : k === "#" ? 12 : Number(k));
    entries.sort((a, b) => order(a[0]) - order(b[0]));
    el.menuBoard.classList.toggle("dim", false);
    if (!entries.length) {
      const nav = [["*", "Back to main menu"], ["0", "Repeat the question"]];
      if (S.meta.input_mode === "digits") nav.unshift(["#", "Send typed digits"]);
      el.menuBoard.replaceChildren(...nav.map(([k, l]) => menuRow(k, l)));
      return;
    }
    el.menuBoard.replaceChildren(...entries.map(([k, l]) => menuRow(k, l)));
  }
  function menuRow(key, label) {
    return h("li", {}, h("button", { onclick: () => pressKey(key), "aria-label": `Press ${key}: ${label}` },
      h("span", { class: "k" }, key === "*" ? "✱" : key), h("span", { class: "lbl" }, label), h("span", { class: "go" }, "PRESS")));
  }
  function renderBoardIdle() {
    setFlap("STANDBY");
    el.flapState.textContent = S.call === "ended" ? "Call ended" : "Line idle";
    el.expectsTag.hidden = true;
    el.menuBoard.replaceChildren(h("li", { class: "empty" }, "Start a call to see the live keypad menu. You can also just start typing or speaking."));
  }

  function renderWallet() {
    el.walletCount.textContent = S.bookings.length;
    el.tabBadge.hidden = !S.bookings.length;
    el.tabBadge.textContent = S.bookings.length;
    if (!S.bookings.length) {
      el.wallet.replaceChildren(h("p", { class: "wallet-empty" }, "Tickets you book on this call appear here. Tap one to check or cancel it."));
      return;
    }
    el.wallet.replaceChildren(...S.bookings.slice().reverse().map((b) => {
      const ok = b.status === "CONFIRMED";
      return h("button", {
        class: `wallet-item ${ok ? "ok" : "cancel"}`,
        title: ok ? "Check PNR status" : "Cancelled ticket",
        onclick: () => send(`PNR status ${b.pnr}`, "tap"),
      }, h("span", { class: "wt" }, b.train_display), h("span", { class: "wp" }, `${b.pnr} · ${b.train_class}`),
        h("span", { class: "ws" }, ok ? "CONFIRMED" : "CANCELLED"));
    }));
  }

  /** Split-flap animation: every character spins briefly, then lands left-to-right. */
  let flapTimer = null;
  function setFlap(text) {
    const target = text.toUpperCase();
    if (el.flapFlow.dataset.text === target) return;
    el.flapFlow.dataset.text = target;
    el.flapFlow.setAttribute("aria-label", target);
    clearInterval(flapTimer);
    const chars = target.split("");
    const cells = chars.map((c) => h("span", { class: c === " " ? "flap space" : "flap spin" }, c === " " ? "" : "A"));
    el.flapFlow.replaceChildren(...cells);
    const glyphs = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
    let tick = 0;
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    flapTimer = setInterval(() => {
      tick++;
      cells.forEach((cell, i) => {
        if (chars[i] === " ") return;
        if (reduce || tick > 4 + i * 1.5) { cell.textContent = chars[i]; cell.classList.remove("spin"); }
        else cell.textContent = glyphs[(Math.random() * glyphs.length) | 0];
      });
      if (reduce || tick > 6 + chars.length * 1.5) clearInterval(flapTimer);
    }, 45);
  }

  // ------------------------------------------------- contextual suggestions
  function renderSuggestions() {
    const m = S.meta;
    let items = [];
    const nav = [["Main menu", "main menu"]];
    if (!S.sessionId || m.flow === "train_main" || !m.flow) {
      items = [["Book a ticket", "Book a ticket"], ["Train status", "Check train status"], ["PNR status", "Check PNR status"],
        ["Fare enquiry", "Fare enquiry"], ["Trains between stations", "Trains between stations"], ["Seat availability", "Seat availability"],
        ["Talk to an agent", "Talk to agent"]];
    } else if (m.expects === "train_number") {
      items = SAMPLE_TRAINS.map(([n, name]) => [h("span", {}, h("b", {}, n), name), n]).concat(nav);
    } else if (m.expects === "train_class") {
      items = [["Sleeper", "Sleeper"], ["AC 3 Tier", "AC 3 Tier"], ["Tatkal", "Tatkal"]].concat(nav);
    } else if (m.expects === "class") {
      items = [["Sleeper", "Sleeper"], ["AC 3 Tier", "AC 3 Tier"], ["AC 2 Tier", "AC 2 Tier"]];
      if (m.flow === "fare_enquiry") items.push(["First AC", "First AC"]);
      items = items.concat(nav);
    } else if (m.expects === "pnr") {
      items = S.bookings.filter((b) => b.status === "CONFIRMED").map((b) => [h("span", {}, h("b", {}, "PNR"), b.pnr), b.pnr]);
      if (!items.length) items.push([h("span", {}, h("b", {}, "e.g."), "4521873690"), "4521873690"]);
      items = items.concat(nav);
    } else if (m.expects === "source_station" || m.expects === "destination_station") {
      items = STATIONS.map((s) => [s, s]).concat(nav);
    } else if (m.expects === "stations") {
      items = [["Hyderabad → Visakhapatnam", "Hyderabad to Visakhapatnam"], ["New Delhi → Howrah", "New Delhi to Howrah"],
        ["Mumbai → Ahmedabad", "Mumbai Central to Ahmedabad"]].concat(nav);
    } else if (m.expects === "travel_date") {
      const d = new Date(Date.now() + 2 * 864e5);
      const ds = `${String(d.getDate()).padStart(2, "0")}-${String(d.getMonth() + 1).padStart(2, "0")}-${d.getFullYear()}`;
      items = [["Today", "Today"], ["Tomorrow", "Tomorrow"], [ds, ds]].concat(nav);
    } else {
      items = nav;
    }
    el.suggestions.replaceChildren(...items.map(([label, value], i) =>
      h("button", { class: "sugg", type: "button", style: `animation-delay:${i * 35}ms`, onclick: () => send(value, "tap") }, label)));
  }

  // ================================================================ keypad
  function renderDigitEntry() {
    const on = S.sessionId && S.meta.input_mode === "digits";
    el.digitEntry.hidden = !on;
    if (!on) return;
    const n = S.meta.digits || 10;
    el.digitLabel.textContent = S.meta.expects === "pnr" ? "Dial your PNR" : "Dial train number";
    const slots = [];
    for (let i = 0; i < n; i++) {
      const c = S.digitBuf[i];
      slots.push(h("span", { class: c ? "filled" : i === S.digitBuf.length ? "cursor" : "" }, c || ""));
    }
    el.digitSlots.replaceChildren(...slots);
  }

  function flashKey(key) {
    const btn = el.keypad.querySelector(`[data-key="${CSS.escape(key)}"]`);
    if (!btn) return;
    btn.classList.add("pressed");
    setTimeout(() => btn.classList.remove("pressed"), 140);
    dtmfTone(key);
  }

  function pressKey(key) {
    flashKey(key);
    stopSpeaking();
    const digitMode = S.sessionId && S.meta.input_mode === "digits";
    if (digitMode && /[0-9]/.test(key)) {
      S.digitBuf += key;
      renderDigitEntry();
      if (S.digitBuf.length >= (S.meta.digits || 10)) submitDigits();
      return;
    }
    if (digitMode && key === "*" && S.digitBuf) {
      S.digitBuf = S.digitBuf.slice(0, -1);
      renderDigitEntry();
      return;
    }
    if (digitMode && key === "#" && S.digitBuf) return submitDigits();
    send(key, "keypad");
  }
  function submitDigits() {
    const v = S.digitBuf;
    S.digitBuf = "";
    renderDigitEntry();
    send(v, "keypad");
  }

  /** Real dual-tone multi-frequency sound for each key (it is an IVR after all). */
  const DTMF = { 1: [697, 1209], 2: [697, 1336], 3: [697, 1477], 4: [770, 1209], 5: [770, 1336], 6: [770, 1477],
    7: [852, 1209], 8: [852, 1336], 9: [852, 1477], "*": [941, 1209], 0: [941, 1336], "#": [941, 1477] };
  function dtmfTone(key) {
    try {
      const freqs = DTMF[key];
      if (!freqs) return;
      S.audioCtx = S.audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      const ctx = S.audioCtx, gain = ctx.createGain();
      gain.gain.value = 0.05;
      gain.connect(ctx.destination);
      freqs.forEach((f) => {
        const o = ctx.createOscillator();
        o.frequency.value = f;
        o.connect(gain);
        o.start();
        o.stop(ctx.currentTime + 0.12);
      });
    } catch { /* audio not available */ }
  }

  // ================================================================= voice
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  const norm = (s) => s.toLowerCase().replace(/[^a-z0-9 ]/g, "").replace(/\s+/g, " ").trim();

  // Half-duplex voice: the browser's echo cancellation does not cover its own
  // speech synthesis, so the mic is paused while the IVR speaks and reopened
  // shortly after (ECHO_TAIL_MS skips the room echo). Interrupt by tapping the
  // mic button, pressing a key or typing.
  const ECHO_TAIL_MS = 900;

  function pauseListening() {
    S.micPaused = true;
    clearTimeout(S.resumeTimer);
    if (S.recog && S.listening) { try { S.recog.abort(); } catch {} }
    el.caption.textContent = "";
    setVoiceUi();
  }

  function resumeListening(delay = ECHO_TAIL_MS) {
    clearTimeout(S.resumeTimer);
    S.resumeTimer = setTimeout(() => {
      if (S.speaking) return;
      S.micPaused = false;
      if (S.voiceOn && S.recog && !S.listening) { try { S.recog.start(); } catch {} }
      setVoiceUi();
    }, delay);
  }

  /** Last line of defence: a long phrase that is a slice of what we just said is our own echo. */
  function isEcho(n) {
    if (!S.lastUtter || !n) return false;
    return n.split(" ").length >= 4 && S.lastUtter.includes(n);
  }

  function initRecognition() {
    if (!SpeechRec) return null;
    const r = new SpeechRec();
    r.continuous = true;
    r.interimResults = true;
    r.lang = "en-IN";
    r.onstart = () => { S.listening = true; setVoiceUi(); };
    r.onresult = (ev) => {
      // Anything heard while the IVR is talking (or in its echo tail) is the IVR itself.
      if (S.speaking || S.micPaused || Date.now() < S.echoGuardUntil) { el.caption.textContent = ""; return; }
      let interim = "";
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const res = ev.results[i];
        const text = res[0].transcript.trim();
        if (!text) continue;
        if (!res.isFinal) { interim += text + " "; continue; }
        el.caption.textContent = "";
        if (isEcho(norm(text))) continue;
        send(text, "voice");
      }
      if (interim) el.caption.textContent = `“${interim.trim()}”`;
    };
    r.onerror = (ev) => {
      if (ev.error === "not-allowed" || ev.error === "service-not-allowed") {
        disableVoice();
        showMicAlert();
      }
    };
    r.onend = () => {
      S.listening = false;
      el.caption.textContent = "";
      if (S.voiceOn && !S.micPaused && !S.speaking) {
        setTimeout(() => { try { S.recog && S.voiceOn && !S.micPaused && !S.speaking && !S.listening && S.recog.start(); } catch {} }, 250);
      }
      setVoiceUi();
    };
    return r;
  }

  async function enableVoice(auto = false) {
    if (!SpeechRec) {
      if (!auto) toast("Voice input needs Chrome or Edge. You can still type or dial.", "err");
      return;
    }
    try {
      if (navigator.mediaDevices?.getUserMedia) {
        S.micStream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
        attachAnalyser(S.micStream);
      }
    } catch (e) {
      if (e && (e.name === "NotAllowedError" || e.name === "SecurityError")) {
        showMicAlert();
        if (!auto) toast("Microphone permission was denied", "err");
      } else if (!auto) {
        toast("No microphone detected — you can still type or dial.", "err");
      }
      return;
    }
    el.micAlert.hidden = true;
    S.voiceOn = true;
    localStorage.setItem("ivr.voice", "on");
    S.recog = S.recog || initRecognition();
    if (S.speaking) S.micPaused = true; // opens automatically when the IVR stops talking
    else { S.micPaused = false; try { S.recog.start(); } catch { /* already running */ } }
    setVoiceUi();
    if (!auto) toast("Hands-free on — just speak", "ok");
  }

  function disableVoice(remember = true) {
    S.voiceOn = false;
    if (remember) localStorage.setItem("ivr.voice", "off");
    try { S.recog && S.recog.stop(); } catch {}
    if (S.micStream) S.micStream.getTracks().forEach((t) => t.stop());
    S.micStream = null;
    S.analyser = null;
    el.caption.textContent = "";
    setVoiceUi();
  }

  function setVoiceUi() {
    el.app.dataset.voice = S.voiceOn ? "on" : "off";
    el.micBtn.setAttribute("aria-pressed", String(S.voiceOn));
    el.micLabel.textContent = !S.voiceOn ? "Hands-free off"
      : S.speaking ? "IVR speaking — tap to interrupt"
      : S.listening ? "Listening — speak now" : "Hands-free on";
    if (!S.speaking && S.call !== "connecting") setOrb(S.voiceOn ? "listening" : "idle");
  }

  function showMicAlert() {
    el.hostName.textContent = location.host || "this page";
    el.micAlert.hidden = false;
  }

  function attachAnalyser(stream) {
    try {
      S.audioCtx = S.audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      const src = S.audioCtx.createMediaStreamSource(stream);
      const an = S.audioCtx.createAnalyser();
      an.fftSize = 128;
      src.connect(an);
      S.analyser = an;
    } catch { S.analyser = null; }
  }

  // ------------------------------------------------------------------ TTS
  function pickVoice() {
    const voices = speechSynthesis.getVoices();
    const prefs = [/en-IN/i, /Google UK English Female/i, /en-GB/i, /Samantha|Google US English/i, /^en/i];
    for (const p of prefs) {
      const v = voices.find((x) => p.test(x.lang) || p.test(x.name));
      if (v) return v;
    }
    return null;
  }

  function speak(text) {
    if (!("speechSynthesis" in window) || !S.ttsOn) return;
    stopSpeaking(false);
    const spoken = text
      .replace(/₹\s?([\d,]+)/g, "$1 rupees")
      .replace(/\b\d{5,10}\b/g, (m) => m.split("").join(" "))
      .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/gu, "");
    const u = new SpeechSynthesisUtterance(spoken);
    S.voice = S.voice || pickVoice();
    if (S.voice) u.voice = S.voice;
    u.rate = 1.02;
    S.currentUtter = u;
    S.speaking = true;
    S.lastUtter = norm(spoken);
    pauseListening(); // close the mic BEFORE any sound comes out
    setOrb("speaking");

    const startedAt = Date.now();
    const done = () => {
      if (S.currentUtter !== u) return; // a cancelled, older utterance finishing late
      clearInterval(S.ttsWatchdog);
      S.currentUtter = null;
      S.speaking = false;
      S.echoGuardUntil = Date.now() + ECHO_TAIL_MS;
      setTimeout(() => { if (!S.speaking) S.lastUtter = ""; }, 2500);
      setOrb(S.voiceOn ? "listening" : "idle");
      resumeListening();
      if (S.pendingEnd) setTimeout(() => endCall("Transferred to agent"), 800);
    };
    u.onend = done;
    u.onerror = done;
    // Some browsers never fire onend: reopen the mic once the synthesiser is idle.
    clearInterval(S.ttsWatchdog);
    S.ttsWatchdog = setInterval(() => {
      if (Date.now() - startedAt > 1500 && !speechSynthesis.speaking && !speechSynthesis.pending) done();
    }, 500);
    speechSynthesis.speak(u);
  }

  /** Stop the IVR's voice (caller interrupt). Reopens the mic quickly unless `resume` is false. */
  function stopSpeaking(resume = true) {
    if (!("speechSynthesis" in window)) return;
    const wasSpeaking = S.speaking || speechSynthesis.speaking || speechSynthesis.pending;
    clearInterval(S.ttsWatchdog);
    S.currentUtter = null;
    speechSynthesis.cancel();
    if (!wasSpeaking) return;
    S.speaking = false;
    setOrb(S.voiceOn ? "listening" : "idle");
    if (resume) {
      S.echoGuardUntil = Date.now() + 300;
      resumeListening(300);
    }
  }

  // ============================================================ orb canvas
  function setOrb(mode) { el.orb.dataset.mode = mode; }

  function drawOrb() {
    const c = el.canvas, ctx = c.getContext("2d");
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const size = c.clientWidth || 210;
    if (c.width !== size * dpr) { c.width = c.height = size * dpr; }
    const W = c.width, cx = W / 2, R = W * 0.36, bars = 72;
    let levels = null;
    if (S.analyser && el.orb.dataset.mode === "listening") {
      levels = new Uint8Array(S.analyser.frequencyBinCount);
      S.analyser.getByteFrequencyData(levels);
    }
    const mode = el.orb.dataset.mode, t = performance.now() / 1000;
    ctx.clearRect(0, 0, W, W);
    const color = mode === "listening" ? "67,209,158" : mode === "speaking" || mode === "thinking" ? "245,177,61" : "126,133,147";
    for (let i = 0; i < bars; i++) {
      const a = (i / bars) * Math.PI * 2 - Math.PI / 2;
      let amp;
      if (levels) amp = (levels[i % levels.length] / 255) * 0.9 + 0.05;
      else if (mode === "speaking") amp = 0.25 + 0.35 * Math.abs(Math.sin(t * 6 + i * 0.5) * Math.sin(t * 2.3 + i * 0.13));
      else if (mode === "thinking") amp = 0.12 + 0.3 * Math.max(0, Math.sin(t * 5 - i * 0.35));
      else amp = 0.06 + 0.04 * Math.sin(t * 1.5 + i * 0.4);
      const len = amp * W * 0.11;
      ctx.strokeStyle = `rgba(${color},${0.35 + amp * 0.6})`;
      ctx.lineWidth = 2 * dpr;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * R, cx + Math.sin(a) * R);
      ctx.lineTo(cx + Math.cos(a) * (R + len), cx + Math.sin(a) * (R + len));
      ctx.stroke();
    }
    requestAnimationFrame(drawOrb);
  }

  // ===================================================== transcript export
  function transcriptData() {
    return S.summary || {
      session_id: S.sessionId || "local_session",
      exported_at: new Date().toISOString(),
      transcript: S.history,
      collected_data: { user_bookings: S.bookings },
    };
  }
  function download(name, content, type) {
    const url = URL.createObjectURL(new Blob([content], { type }));
    const a = h("a", { href: url, download: name });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 500);
  }
  function exportJson() {
    download(`ivr_transcript_${Date.now()}.json`, JSON.stringify(transcriptData(), null, 2), "application/json");
  }
  function exportTxt() {
    const d = transcriptData();
    const lines = [`Signal Box IVR — call transcript`, `Session: ${d.session_id}`];
    if (d.duration_seconds != null) lines.push(`Duration: ${d.duration_seconds}s · Exchanges: ${d.total_exchanges}`);
    lines.push("".padEnd(60, "-"));
    for (const m of d.transcript || []) {
      const time = m.timestamp ? new Date(m.timestamp).toLocaleTimeString() : "";
      lines.push(`[${time}] ${m.type === "user" ? "CALLER" : "IVR   "}: ${m.message}`);
    }
    download(`ivr_transcript_${Date.now()}.txt`, lines.join("\n"), "text/plain");
  }

  // ================================================================ wiring
  function toggleCall() {
    if (S.sessionId || S.call === "connecting") endCall("Call ended by caller");
    else startCall().catch(() => {});
  }

  function setTab(tab) {
    el.app.dataset.tab = tab;
    document.querySelectorAll(".tabbar button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
  }

  function init() {
    el.callBtn.addEventListener("click", toggleCall);
    el.callBtnMini.addEventListener("click", toggleCall);
    // While the IVR is talking, the mic button means "interrupt", not "turn voice off".
    const toggleVoice = () => (S.voiceOn && S.speaking ? stopSpeaking() : S.voiceOn ? disableVoice() : enableVoice());
    el.micBtn.addEventListener("click", toggleVoice);
    el.composerMic.addEventListener("click", toggleVoice);
    if (!SpeechRec) {
      el.micBtn.title = el.composerMic.title = "Voice input needs Chrome or Edge";
      el.micLabel.textContent = "Voice needs Chrome / Edge";
    }

    el.ttsToggle.setAttribute("aria-pressed", String(S.ttsOn));
    el.ttsToggle.addEventListener("click", () => {
      S.ttsOn = !S.ttsOn;
      localStorage.setItem("ivr.tts", S.ttsOn ? "on" : "off");
      el.ttsToggle.setAttribute("aria-pressed", String(S.ttsOn));
      if (!S.ttsOn) stopSpeaking();
      toast(S.ttsOn ? "Assistant voice on" : "Assistant voice muted");
    });

    el.composer.addEventListener("submit", (e) => {
      e.preventDefault();
      const v = el.textInput.value.trim();
      if (!v) return;
      el.textInput.value = "";
      send(v, "text");
    });

    el.keypad.addEventListener("click", (e) => {
      const key = e.target.closest(".key")?.dataset.key;
      if (key) pressKey(key);
    });
    document.addEventListener("keydown", (e) => {
      if (e.target.closest("input, textarea") || e.metaKey || e.ctrlKey || e.altKey) return;
      if ("0123456789*#".includes(e.key) && e.key.length === 1) { e.preventDefault(); pressKey(e.key); }
      else if (e.key === "Backspace" && S.digitBuf) { e.preventDefault(); S.digitBuf = S.digitBuf.slice(0, -1); renderDigitEntry(); }
      else if (e.key === "Enter" && S.digitBuf) { e.preventDefault(); submitDigits(); }
    });

    document.querySelectorAll(".try").forEach((b) => b.addEventListener("click", () => send(b.dataset.say, "tap")));
    el.exportJson.addEventListener("click", exportJson);
    el.exportTxt.addEventListener("click", exportTxt);
    el.clearBtn.addEventListener("click", () => {
      if (S.sessionId) { el.stream.replaceChildren(h("div", { class: "track", id: "track" })); addNote("View cleared — the call is still connected."); }
      else location.reload();
    });
    document.querySelectorAll(".tabbar button").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));

    if ("speechSynthesis" in window) speechSynthesis.onvoiceschanged = () => (S.voice = pickVoice());
    setInterval(() => (el.boardClock.textContent = nowTime()), 1000);
    el.boardClock.textContent = nowTime();

    renderBoardIdle();
    renderSuggestions();
    checkHealth();
    requestAnimationFrame(drawOrb);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
