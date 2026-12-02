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

  window.JarvisTools = { register, get, declarations, collector, route };
})();
