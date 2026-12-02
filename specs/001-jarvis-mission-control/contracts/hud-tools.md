# Contract: HUD tool modules and dispatch

Version 1.0.0. These are browser modules in `frontend/public/`, loaded by `jarvis-hud.html`.

## Tool module shape (shared by `jarvis-lights.js` and `jarvis-mission-control.js`)

```js
window.JarvisTools.register({
  name: 'mc_briefing',              // the function name the model calls
  tool: { type: 'function', function: { name, description, parameters } },
  kind: 'read' | 'write',           // read: data goes back to the model; write: speak message
  confirm: (args) => null | { prompt: string },   // non-null = needs a spoken yes first
  run: async (api, args, ctx) => ({ message: string, data?: object, ok: boolean }),
});
```

- `ctx` is `{ utterance }`: the transcript of the turn that produced the call.
- `run` never throws. A failed request resolves with `ok: false` and a `message` fit to speak. That message is the route's `detail`, or "I couldn't reach Mission Control, sir."

## Registry and collector (`jarvis-tools.js`, new)

- **`JarvisTools.register(def)`**: names must be unique, and registering one twice throws.
- **`JarvisTools.declarations(names?)`**: returns the `tools` array for a chat request.
- **`JarvisTools.collector()`**: replaces `JarvisLights.collector()`. It joins streamed `tool_calls` deltas into whole calls, and `.calls()` returns `[{name, args}]` for registered names. Unknown names are dropped and logged.
- **`JarvisTools.route(transcript, projectNames)`**: returns `'mc'` or `'chat'`. This is the pre-router in research R4, and it is a pure function.

`jarvis-lights.js` keeps its current behaviour and registers through `JarvisTools`. `window.JarvisLights` stays as an alias for one release.

## Mission Control tools

| Tool | kind | Arguments | Route |
|---|---|---|---|
| `mc_briefing` | read | – | `GET /briefing` |
| `mc_list_asks` | read | `status?`, `project?` | `GET /asks` |
| `mc_project` | read | `project` | `GET /projects/{key}` |
| `mc_answer_ask` | write, **confirm always** | `ask_id` or `project`, `answer` | `POST /asks/{id}/answer` |
| `mc_raise_ask` | write | `project`, `ask`, `type`, `urgency`, `options?`, `context?` | `POST /asks` |
| `mc_close_ask` | write | `ask_id`, `status` | `POST /asks/{id}/close` |
| `mc_set_stage` | write, **confirm if stage = Killed** | `project`, `stage` | `POST /projects/{key}/stage` |
| `mc_report` | write | `project`, `update`, `next_action?` | `POST /projects/{key}/report` |

If `mc_answer_ask` is given `project` rather than `ask_id`, the HUD first lists the open asks for that project. Exactly one must be open, or the reply asks which one.

## Turn flow in `ask()`

1. Run `route(transcript)`.
   - `'mc'` uses `TOOL_MODEL`, the Mission Control and lights declarations, and history trimmed to the system message plus the last 6 exchanges.
   - `'chat'` uses `MODEL` and the lights tool, as today.
2. Stream the reply and collect the calls.
3. For each **write** call:
   - If `confirm(args)` is non-null, speak `prompt`, store `pending = {def, args, utterance, expires: now + 20 s}`, and stop.
   - Otherwise call `run`, and speak `message` at once. There is no second model turn.
4. For **read** calls:
   1. `run` each one.
   2. Append the assistant `tool_calls` message and one `role:'tool'` message per call, holding `JSON.stringify(data)`.
   3. Make one streamed follow-up call to `TOOL_MODEL` **without `tools`**, and speak it.
5. While `pending` is set, the next transcript is checked before step 1:
   - `/^(yes|yeah|yep|go ahead|do it|send it|confirm(ed)?|please do)\b/i` runs it with `confirmed: true`;
   - `/^(no|nope|cancel|don't|stop|leave it)\b/i` drops it, and Jarvis says "Left as it was, sir.";
   - anything else drops it and is handled as a fresh turn.
6. Send the latency marks to `/v1/hud/latency`.

## Persona at boot

`GET /v1/persona` provides the persona text.

- **Chat turns**: `messages[0].content` is the persona text plus one line about the lights tool.
- **Tool turns**: the persona plus the Mission Control rules block, which includes the `board_text` warning from research R7.
- **Fallback**: on a fetch failure, use the current hardcoded `SYSTEM` string.
