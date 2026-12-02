// JARVIS wake word: browser client for the local "Hey Jarvis" sidecar
// (hud/wake_sidecar.py). The sidecar listens to the mic; this connects to its
// event socket, calls onWake when it hears the phrase, and tells it when Jarvis
// is speaking so he does not wake himself.
// See specs/001-jarvis-mission-control/contracts/wake-sidecar.md.
//
//   JarvisWake.connect(onWake, onStatus)  start (and keep) the connection
//   JarvisWake.speaking(on)               tell the sidecar TTS is playing
//   JarvisWake.available                  true while the socket is open
//
// onWake(event)    event = { type:'wake', score, threshold, t_detect }
// onStatus(status) status = { available:boolean, mic:'open'|'busy'|'none'|null }
//
// While `available` is false the HUD keeps its Web Speech fallback.
(function () {
  'use strict';

  const URL = 'ws://127.0.0.1:8732/events';
  const OPEN = 1;
  const BACKOFF_START_MS = 500;
  const BACKOFF_MAX_MS = 10000;
  // The sidecar clears a speaking flag after 30 s without a refresh.
  const SPEAKING_REFRESH_MS = 10000;

  let sock = null;
  let onWake = () => {};
  let onStatus = () => {};
  let backoff = BACKOFF_START_MS;
  let retryTimer = null;
  let started = false;
  let isSpeaking = false;
  let heartbeat = null;
  let mic = null;

  function isOpen() {
    return !!sock && sock.readyState === OPEN;
  }

  function status() {
    onStatus({ available: isOpen(), mic: isOpen() ? mic : null });
  }

  function send(obj) {
    if (!isOpen()) return;
    try {
      sock.send(JSON.stringify(obj));
    } catch (_) {
      /* the close handler will reconnect */
    }
  }

  function scheduleReconnect() {
    if (retryTimer !== null) return;
    const delay = backoff;
    backoff = Math.min(backoff * 2, BACKOFF_MAX_MS);
    retryTimer = setTimeout(() => {
      retryTimer = null;
      open();
    }, delay);
  }

  function open() {
    const WS = window.WebSocket;
    if (typeof WS !== 'function') return;
    let s;
    try {
      s = new WS(URL);
    } catch (_) {
      scheduleReconnect();
      return;
    }
    sock = s;
    s.onopen = () => {
      if (sock !== s) return;
      backoff = BACKOFF_START_MS;
      if (isSpeaking) send({ type: 'speaking', on: true });
      status();
    };
    s.onmessage = (e) => {
      if (sock !== s) return;
      let msg;
      try {
        msg = JSON.parse(e.data);
      } catch (_) {
        return;
      }
      if (!msg || typeof msg !== 'object') return;
      if (msg.type === 'wake') {
        try {
          onWake(msg);
        } catch (err) {
          console.error('JarvisWake onWake failed', err);
        }
      } else if (msg.type === 'status') {
        mic = msg.mic || null;
        status();
      }
    };
    s.onerror = () => {
      /* onclose always follows; reconnect there */
    };
    s.onclose = () => {
      if (sock !== s) return;
      sock = null;
      mic = null;
      status();
      if (started) scheduleReconnect();
    };
  }

  function connect(wakeCb, statusCb) {
    if (typeof wakeCb === 'function') onWake = wakeCb;
    if (typeof statusCb === 'function') onStatus = statusCb;
    if (started) return;
    started = true;
    open();
  }

  function speaking(on) {
    isSpeaking = !!on;
    if (heartbeat !== null) {
      clearInterval(heartbeat);
      heartbeat = null;
    }
    send({ type: 'speaking', on: isSpeaking });
    if (isSpeaking) {
      heartbeat = setInterval(() => send({ type: 'speaking', on: true }), SPEAKING_REFRESH_MS);
    }
  }

  window.JarvisWake = {
    connect,
    speaking,
    get available() {
      return isOpen();
    },
  };
})();
