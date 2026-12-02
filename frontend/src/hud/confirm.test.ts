import { afterEach, describe, expect, it, vi } from 'vitest';
import { loadHud } from './load';

const writeDef = (run = vi.fn(async () => ({ ok: true, message: 'Quizly is now Killed, sir.' }))) => ({
  name: 'mc_set_stage',
  kind: 'write',
  tool: { type: 'function', function: { name: 'mc_set_stage', description: '', parameters: { type: 'object', properties: {} } } },
  confirm: (a: any) => (a.stage === 'Killed' ? { prompt: 'Kill Quizly? Shall I go ahead?' } : null),
  run,
});

const readDef = () => ({ ...writeDef(), name: 'mc_briefing', kind: 'read' });

function setup() {
  const T = loadHud(['jarvis-tools.js']).JarvisTools;
  const def = writeDef();
  const args = { project: 'Quizly', stage: 'Killed' };
  return { T, def, args };
}

afterEach(() => {
  vi.useRealTimers();
});

describe('JarvisTools.pending', () => {
  it.each(['yes', 'Yes, please.', 'go ahead', 'send it', 'yeah do it', 'confirmed'])(
    '"%s" runs the held action with confirmed:true',
    async (said) => {
      const { T, def, args } = setup();
      expect(T.pending.hold(def, args, { utterance: 'kill quizly', api: 'http://api' })).toBe(true);
      expect(T.pending.active()).toBe(true);
      expect(T.pending.prompt()).toBe('Kill Quizly? Shall I go ahead?');
      const out = await T.pending.check(said);
      expect(def.run).toHaveBeenCalledWith('http://api', args, { utterance: 'kill quizly', confirmed: true });
      expect(out).toEqual({
        handled: true,
        confirmed: true,
        result: { ok: true, message: 'Quizly is now Killed, sir.' },
        message: 'Quizly is now Killed, sir.',
      });
      expect(T.pending.active()).toBe(false);
    },
  );

  it.each(['no', 'No thanks', 'leave it', 'cancel', "don't", 'don’t bother'])(
    '"%s" drops it and says so',
    async (said) => {
      const { T, def, args } = setup();
      T.pending.hold(def, args, { utterance: 'kill quizly', api: 'x' });
      expect(await T.pending.check(said)).toEqual({ handled: true, confirmed: false, message: 'Left as it was, sir.' });
      expect(def.run).not.toHaveBeenCalled();
      expect(T.pending.active()).toBe(false);
    },
  );

  it('an unrelated sentence drops it and comes back for normal handling', async () => {
    const { T, def, args } = setup();
    T.pending.hold(def, args, { utterance: 'kill quizly', api: 'x' });
    const out = await T.pending.check("  what's the time?  ");
    expect(out).toEqual({ handled: false, transcript: "what's the time?" });
    expect(def.run).not.toHaveBeenCalled();
    expect(T.pending.active()).toBe(false);
    expect(await T.pending.check('yes')).toEqual({ handled: false, transcript: 'yes' });
  });

  it('expires after 20 seconds', async () => {
    vi.useFakeTimers();
    const { T, def, args } = setup();
    T.pending.hold(def, args, { utterance: 'kill quizly', api: 'x' });
    vi.advanceTimersByTime(19_000);
    expect(T.pending.active()).toBe(true);
    vi.advanceTimersByTime(1_001);
    expect(T.pending.active()).toBe(false);
    expect(await T.pending.check('yes')).toEqual({ handled: false, transcript: 'yes' });
    expect(def.run).not.toHaveBeenCalled();
  });

  it('a read result can never create a pending action', async () => {
    const { T, def, args } = setup();
    expect(T.pending.hold(readDef(), args, { utterance: 'x', api: 'x' })).toBe(false);
    expect(T.pending.hold(def, args, { utterance: 'x', api: 'x', source: 'read' })).toBe(false);
    expect(T.pending.hold(undefined, args, {})).toBe(false);
    expect(T.pending.active()).toBe(false);
    expect(await T.pending.check('yes')).toEqual({ handled: false, transcript: 'yes' });
    expect(def.run).not.toHaveBeenCalled();
  });

  it('a newer hold replaces the old one, and clear() drops it', async () => {
    const { T, def, args } = setup();
    const other = writeDef();
    T.pending.hold(def, args, { utterance: 'a', api: 'x' });
    T.pending.hold(other, args, { utterance: 'b', api: 'x' });
    await T.pending.check('yes');
    expect(def.run).not.toHaveBeenCalled();
    expect(other.run).toHaveBeenCalledOnce();
    T.pending.hold(def, args, { utterance: 'a', api: 'x' });
    T.pending.clear();
    expect(T.pending.active()).toBe(false);
  });

  it('a run that throws still resolves to something to say', async () => {
    const { T, args } = setup();
    const def = writeDef(vi.fn(async () => {
      throw new Error('boom');
    }));
    T.pending.hold(def, args, { utterance: 'a', api: 'x' });
    const out = await T.pending.check('yes');
    expect(out.handled).toBe(true);
    expect(out.result.ok).toBe(false);
    expect(out.message).toBe("That didn't go through, sir.");
  });

  it('end to end: a held Killed posts confirmed:true to the server', async () => {
    const fetch = vi.fn(async () => ({ ok: true, json: async () => ({ data: {}, message: 'Quizly is now Killed, sir.' }) }));
    const w = loadHud(['jarvis-tools.js', 'jarvis-mission-control.js'], { fetch });
    const def = w.JarvisTools.get('mc_set_stage');
    const args = '{"project":"Quizly","stage":"Killed"}';
    expect(def.confirm(args)).not.toBeNull();
    w.JarvisTools.pending.hold(def, args, { utterance: 'kill quizly', api: 'http://api' });
    const out = await w.JarvisTools.pending.check('go ahead');
    expect(out.message).toBe('Quizly is now Killed, sir.');
    const [url, init] = fetch.mock.calls[0] as any;
    expect(url).toBe('http://api/v1/mission-control/projects/Quizly/stage');
    expect(JSON.parse(init.body)).toEqual({ stage: 'Killed', confirmed: true });
  });
});
