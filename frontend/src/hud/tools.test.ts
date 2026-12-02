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
  ])('routes %s to mission control', (t) => {
    expect(tools().route(t, names)).toBe('mc');
  });

  it.each([
    "what's the time?",
    'turn the office lights blue',
    'tell me a joke',
    'set the tv lights to 20 percent',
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
