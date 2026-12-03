import { describe, expect, it, vi } from 'vitest';
import { loadHud } from './load';

const tools = () => loadHud(['jarvis-tools.js']).JarvisTools;

const def = (name: string, kind = 'write') => ({
  name,
  kind,
  tool: { type: 'function', function: { name, description: name, parameters: { type: 'object', properties: {} } } },
  confirm: () => null,
  run: async () => ({ ok: true, message: 'done' }),
});

describe('JarvisTools registry', () => {
  it('rejects a duplicate name', () => {
    const T = tools();
    T.register(def('a'));
    expect(() => T.register(def('a'))).toThrow(/already registered/);
  });

  it('declares registered tools in OpenAI shape, optionally filtered', () => {
    const T = tools();
    T.register(def('a'));
    T.register(def('b', 'read'));
    expect(T.declarations().map((t: any) => t.function.name)).toEqual(['a', 'b']);
    expect(T.declarations(['b'])).toEqual([def('b').tool]);
    expect(T.get('b').kind).toBe('read');
    expect(T.get('nope')).toBeUndefined();
  });
});

describe('JarvisTools.collector', () => {
  it('joins argument deltas split across chunks and indexes', () => {
    const T = tools();
    T.register(def('mc_project', 'read'));
    T.register(def('control_lights'));
    const c = T.collector();
    c.add([{ index: 0, function: { name: 'mc_project', arguments: '{"proj' } }]);
    c.add([{ index: 1, function: { name: 'control_lights', arguments: '{"action":' } }]);
    c.add([{ index: 0, function: { arguments: 'ect":"quizly"}' } }]);
    c.add([{ index: 1, function: { arguments: '"off"}' } }]);
    c.add(undefined);
    expect(c.calls()).toEqual([
      { name: 'mc_project', args: '{"project":"quizly"}' },
      { name: 'control_lights', args: '{"action":"off"}' },
    ]);
  });

  it('accepts object arguments and drops unregistered tools', () => {
    const T = tools();
    T.register(def('a'));
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const c = T.collector();
    c.add([{ index: 0, function: { name: 'a', arguments: { x: 1 } } }]);
    c.add([{ index: 1, function: { name: 'rm_rf', arguments: '{}' } }]);
    expect(c.calls()).toEqual([{ name: 'a', args: '{"x":1}' }]);
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });
});

describe('JarvisTools.route', () => {
  const names = ['quizly', 'Quizly', 'omnis-qr', 'Omnis-QR', 'pqcexpose', 'PQCExpose'];
  it.each([
    "what's waiting on me?",
    'move Quizly to Live',
    'answer the PQCExpose one: option one',
    "what's the state of Omnis-QR?",
    'what is the state of omnis qr',
    'give me the briefing',
    'how is mission control looking',
    'any blocking asks?',
    'close ask 12',
    'mark ask twelve as done',
    'drop ROB-ASK-7',
    'move project 4 to Live',
  ])('routes %s to mission control', (t) => {
    expect(tools().route(t, names)).toBe('mc');
  });

  it.each([
    "what's the time?",
    'turn the office lights blue',
    'tell me a joke',
    'set the tv lights to 20 percent',
    'can I ask one thing',
  ])('keeps %s on chat', (t) => {
    expect(tools().route(t, names)).toBe('chat');
  });

  it('works with no project names', () => {
    expect(tools().route('move it to Live', [])).toBe('mc');
    expect(tools().route('hello', undefined)).toBe('chat');
  });
});

describe('control_lights through the registry', () => {
  const load = (fetchImpl: any) => loadHud(['jarvis-tools.js', 'jarvis-lights.js'], { fetch: fetchImpl });

  it('leaves the lights alone when Rob said nothing about lights', async () => {
    const fetch = vi.fn(async () => ({ ok: true, json: async () => ({ message: 'All the lights are off, sir.' }) }));
    const w = await load(fetch);
    const t = w.JarvisTools.get('control_lights');
    const out = await t.run('http://api', '{"light":"all","action":"off"}', { utterance: 'Close.' });
    expect(out.ok).toBe(false);
    expect(out.message).toContain('"Close"');
    expect(fetch).not.toHaveBeenCalled();
    for (const said of ['turn the office lights off', 'dim the pc to 20 percent', 'make it warm white', 'TV off']) {
      expect(w.JarvisLights.heardLights(said)).toBe(true);
    }
    for (const said of ['Close.', 'close ask 2', 'what time is it']) {
      expect(w.JarvisLights.heardLights(said)).toBe(false);
    }
  });

  it('registers as a write and posts to /v1/lights', async () => {
    const fetch = vi.fn(async () => ({ ok: true, json: async () => ({ message: 'Office roof lights are off, sir.' }) }));
    const w = load(fetch);
    const t = w.JarvisTools.get('control_lights');
    expect(t.kind).toBe('write');
    expect(t.confirm({})).toBeNull();
    expect(w.JarvisTools.declarations()).toEqual([w.JarvisLights.TOOL]);
    const out = await t.run('http://api', '{"light":"office","action":"off"}');
    expect(out).toEqual({ ok: true, message: 'Office roof lights are off, sir.' });
    const [url, init] = fetch.mock.calls[0] as any;
    expect(url).toBe('http://api/v1/lights');
    expect(JSON.parse(init.body)).toMatchObject({ light: 'office', action: 'off' });
  });

  it('speaks the backend detail on a 400 and a fallback when offline', async () => {
    const bad = load(async () => ({ ok: false, json: async () => ({ detail: "I don't have a light called garage." }) }));
    expect(await bad.JarvisTools.get('control_lights').run('x', '{}')).toEqual({
      ok: false, message: "I don't have a light called garage.",
    });
    const down = load(async () => { throw new Error('refused'); });
    expect(await down.JarvisTools.get('control_lights').run('x', '{}')).toEqual({
      ok: false, message: "I couldn't reach the lights, sir.",
    });
    expect(await down.JarvisLights.run('x', '{}')).toBe("I couldn't reach the lights, sir.");
  });
});

describe('JarvisTools.clock', () => {
  // Wednesday 2 December 2026, local time.
  const at = (h: number, m: number) => new Date(2026, 11, 2, h, m);
  const clock = () => tools().clock;

  it('spots plain time and date questions', () => {
    const c = clock();
    for (const q of ['What time is it?', "what's the time", 'Jarvis, tell me the time', 'time is it now'])
      expect(c.kind(q)).toBe('time');
    for (const q of ["What's the date today?", 'what is the date', "what's today's date"])
      expect(c.kind(q)).toBe('date');
    for (const q of ['What day is it?', 'which day is it today', 'what day is today'])
      expect(c.kind(q)).toBe('day');
  });

  it('leaves other questions with the model', () => {
    const c = clock();
    for (const q of [
      'What time is the meeting?',
      "what's the time in Tokyo",
      'what day is the launch',
      'set a timer',
      "what's waiting on me?",
    ])
      expect(c.kind(q)).toBeNull();
  });

  it('says the time the way a person would', () => {
    const c = clock();
    expect(c.spokenTime(at(13, 50))).toBe('ten to two in the afternoon');
    expect(c.spokenTime(at(9, 0))).toBe("nine o'clock in the morning");
    expect(c.spokenTime(at(14, 15))).toBe('quarter past two in the afternoon');
    expect(c.spokenTime(at(19, 30))).toBe('half past seven in the evening');
    expect(c.spokenTime(at(10, 45))).toBe('quarter to eleven in the morning');
    expect(c.spokenTime(at(8, 7))).toBe('seven minutes past eight in the morning');
    expect(c.spokenTime(at(16, 38))).toBe('twenty-two minutes to five in the afternoon');
    expect(c.spokenTime(at(12, 0))).toBe('midday');
    expect(c.spokenTime(at(0, 0))).toBe('midnight');
    expect(c.spokenTime(at(23, 55))).toBe('five to midnight');
    expect(c.spokenTime(at(11, 35))).toBe('twenty-five to twelve in the morning');
    expect(c.spokenTime(at(0, 20))).toBe('twenty past midnight');
  });

  it('answers in one sentence', () => {
    const c = clock();
    expect(c.answer('What time is it?', at(13, 50))).toBe("It's ten to two in the afternoon, sir.");
    expect(c.answer("What's the date?", at(13, 50))).toBe(
      "It's Wednesday the second of December, twenty twenty-six, sir.",
    );
    expect(c.answer('What day is it?', at(13, 50))).toBe("It's Wednesday, sir. The second of December.");
    expect(c.answer('What time is the meeting?', at(13, 50))).toBeNull();
  });
});
