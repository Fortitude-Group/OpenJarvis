// JARVIS tools: one registry for every tool the HUD's chat model can call
// (lights, Mission Control, ...). A tool module registers itself; the HUD asks
// for declarations, collects streamed tool calls, and dispatches by name.
// See specs/001-jarvis-mission-control/contracts/hud-tools.md.
(function () {
  'use strict';

  const registry = new Map();

  function register(def) {
    if (!def || !def.name) throw new Error('A tool needs a name.');
    if (registry.has(def.name)) throw new Error(`Tool ${def.name} is already registered.`);
    registry.set(def.name, {
      kind: 'write',
      confirm: () => null,
      ...def,
    });
  }

  function get(name) {
    return registry.get(name);
  }

  function declarations(names) {
    const pick = names ? names.filter((n) => registry.has(n)) : [...registry.keys()];
    return pick.map((n) => registry.get(n).tool);
  }

  // Collects streamed tool_call deltas (OpenAI shape) into whole calls.
  function collector() {
    const calls = [];
    return {
      add(deltas) {
        for (const d of deltas || []) {
          const i = d.index ?? calls.length;
          const c = (calls[i] = calls[i] || { name: '', args: '' });
          if (d.function?.name) c.name = d.function.name;
          const args = d.function?.arguments;
          if (args != null) c.args += typeof args === 'string' ? args : JSON.stringify(args);
        }
      },
      calls() {
        const out = [];
        for (const c of calls) {
          if (!c) continue;
          if (registry.has(c.name)) out.push({ name: c.name, args: c.args });
          else console.warn('[jarvis-tools] dropped a call to unknown tool', c.name);
        }
        return out;
      },
    };
  }

  // Deterministic pre-router (research R4): board words or a known project
  // name send the turn to the tool model with the Mission Control tools.
  const STAGES = 'idea|spec|building|pre-?launch|live|marketing|parked|killed';
  const BOARD = new RegExp(
    [
      String.raw`\bwaiting on me\b`,
      String.raw`\bwhat'?s waiting\b`,
      String.raw`\b(blocking|open|any) asks?\b`,
      String.raw`\basks?\b.*\b(waiting|open|blocking)\b`,
      String.raw`\banswer (the|ask)\b`,
      String.raw`\bmission control\b`,
      String.raw`\bbriefing\b`,
      String.raw`\bthe board\b`,
      String.raw`\b(raise|close|drop) (an |the )?ask\b`,
      String.raw`\bprojects?\b`,
      String.raw`\bmove .+ to (${STAGES})\b`,
      String.raw`\b(state|status) of\b`,
    ].join('|'),
    'i',
  );
  const squash = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

  function route(transcript, projectNames) {
    const text = String(transcript || '');
    if (BOARD.test(text)) return 'mc';
    const flat = squash(text);
    for (const n of projectNames || []) {
      const k = squash(n);
      if (k.length >= 3 && flat.includes(k)) return 'mc';
    }
    return 'chat';
  }

  // Spoken confirmation (research R6): a write whose confirm() is non-null is
  // held here, not run. Rob's next transcript decides: yes runs it with
  // ctx.confirmed = true, no drops it, anything else drops it and is handled
  // as a fresh turn. A held action expires after 20 seconds. Only a write the
  // user's own turn produced can be held, never anything from a read result.
  const YES = /^(yes|yeah|yep|go ahead|do it|send it|confirm(ed)?|please do)\b/i;
  const NO = /^(no|nope|cancel|don't|stop|leave it)\b/i;
  const HOLD_MS = 20000;

  const pending = (() => {
    let held = null;
    let timer = null;

    function clear() {
      held = null;
      if (timer) clearTimeout(timer);
      timer = null;
    }

    function active() {
      if (held && Date.now() >= held.expires) clear();
      return held !== null;
    }

    // ctx: { utterance, api, source }. source 'read' is refused outright.
    function hold(def, args, ctx) {
      const c = ctx || {};
      if (!def || def.kind !== 'write' || typeof def.run !== 'function' || c.source === 'read') {
        return false;
      }
      clear();
      const ask = typeof def.confirm === 'function' ? def.confirm(args) : null;
      held = {
        def,
        args,
        utterance: String(c.utterance || ''),
        api: String(c.api || ''),
        prompt: (ask && ask.prompt) || '',
        expires: Date.now() + HOLD_MS,
      };
      timer = setTimeout(clear, HOLD_MS);
      return true;
    }

    // Resolves to { handled: true, confirmed, message, result? } when the
    // transcript answered the held action, or { handled: false, transcript }
    // when it should go through ask() as a normal turn.
    async function check(transcript) {
      const said = String(transcript || '').trim();
      if (!active()) return { handled: false, transcript: said };
      const p = held;
      clear();
      const words = said.replace(/’/g, "'");
      if (YES.test(words)) {
        let result;
        try {
          result = await p.def.run(p.api, p.args, { utterance: p.utterance, confirmed: true });
        } catch {
          result = null;
        }
        if (!result || typeof result.message !== 'string') {
          result = { ok: false, message: "That didn't go through, sir." };
        }
        return { handled: true, confirmed: true, result, message: result.message };
      }
      if (NO.test(words)) return { handled: true, confirmed: false, message: 'Left as it was, sir.' };
      return { handled: false, transcript: said };
    }

    return { hold, check, clear, active, prompt: () => (active() ? held.prompt : '') };
  })();

  window.JarvisTools = { register, get, declarations, collector, route, pending };
})();
