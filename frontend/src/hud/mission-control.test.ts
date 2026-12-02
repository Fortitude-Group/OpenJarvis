import { describe, expect, it, vi } from 'vitest';
import { loadHud } from './load';

const OFFLINE = "I couldn't reach Mission Control, sir.";
const ok = (body: any) => ({ ok: true, json: async () => body });
const bad = (body: any) => ({ ok: false, json: async () => body });

function load(fetchImpl: any) {
  return loadHud(['jarvis-tools.js', 'jarvis-mission-control.js'], { fetch: fetchImpl });
}

const KINDS: Record<string, string> = {
  mc_briefing: 'read',
  mc_list_asks: 'read',
  mc_project: 'read',
  mc_answer_ask: 'write',
  mc_raise_ask: 'write',
  mc_close_ask: 'write',
  mc_set_stage: 'write',
  mc_report: 'write',
};

describe('Mission Control tools: registration', () => {
  it('registers all eight with the contract kinds and OpenAI schemas', () => {
    const w = load(vi.fn());
    for (const [name, kind] of Object.entries(KINDS)) {
      const t = w.JarvisTools.get(name);
      expect(t, name).toBeDefined();
      expect(t.kind).toBe(kind);
      expect(t.tool.type).toBe('function');
      expect(t.tool.function.name).toBe(name);
      expect(t.tool.function.parameters.type).toBe('object');
    }
    expect(w.JarvisMissionControl.names).toEqual(Object.keys(KINDS));
    expect(w.JarvisTools.declarations(w.JarvisMissionControl.names)).toHaveLength(8);
  });

  it('tells the model to use spoken names and never invent answers', () => {
    const w = load(vi.fn());
    const desc = (n: string) => w.JarvisTools.get(n).tool.function.description;
    expect(desc('mc_project')).toMatch(/spoken/i);
    expect(desc('mc_answer_ask')).toMatch(/never invent/i);
  });

  it('always confirms an answer, and confirms a stage change only for Killed', () => {
    const w = load(vi.fn());
    const answer = w.JarvisTools.get('mc_answer_ask');
    expect(answer.confirm({ ask_id: 12, answer: 'option one' }).prompt).toMatch(/option one.*ask 12/);
    expect(answer.confirm({ project: 'PQCExpose', answer: 'x' }).prompt).toMatch(/PQCExpose/);
    expect(answer.confirm({})).not.toBeNull();
    expect(answer.confirm('{"ask_id":3,"answer":"yes"}')).not.toBeNull();
    const stage = w.JarvisTools.get('mc_set_stage');
    expect(stage.confirm({ project: 'Quizly', stage: 'Killed' }).prompt).toMatch(/Quizly/);
    expect(stage.confirm('{"project":"Quizly","stage":"killed"}')).not.toBeNull();
    expect(stage.confirm({ project: 'Quizly', stage: 'Live' })).toBeNull();
    for (const n of ['mc_briefing', 'mc_raise_ask', 'mc_close_ask', 'mc_report']) {
      expect(w.JarvisTools.get(n).confirm({ stage: 'Killed' }), n).toBeNull();
    }
  });
});

describe('Mission Control tools: run()', () => {
  const cases: [string, any, any, string, string, any][] = [
    ['mc_briefing', {}, {}, 'GET', '/briefing', undefined],
    ['mc_list_asks', '{"status":"open","project":"quizly"}', {}, 'GET', '/asks?status=open&project=quizly', undefined],
    ['mc_list_asks', {}, {}, 'GET', '/asks', undefined],
    ['mc_project', { project: 'omnis qr' }, {}, 'GET', '/projects/omnis%20qr', undefined],
    [
      'mc_answer_ask',
      { ask_id: 12, answer: 'option one', confirmed: true },
      { utterance: 'answer the PQCExpose one: option one', confirmed: true },
      'POST',
      '/asks/12/answer',
      { answer: 'option one', utterance: 'answer the PQCExpose one: option one', confirmed: true },
    ],
    [
      'mc_answer_ask',
      { ask_id: 'ROB-ASK-12', answer: 'option one', confirmed: true }, // the model can't confirm
      { utterance: 'option one' },
      'POST',
      '/asks/12/answer',
      { answer: 'option one', utterance: 'option one', confirmed: false },
    ],
    [
      'mc_raise_ask',
      { project: 'quizly', ask: 'Which screenshots lead?', type: 'Decision', urgency: 'Soon', options: '1. A 2. B' },
      {},
      'POST',
      '/asks',
      { project: 'quizly', ask: 'Which screenshots lead?', type: 'Decision', urgency: 'Soon', options: '1. A 2. B', context: '' },
    ],
    ['mc_close_ask', { ask_id: 'ask 14', status: 'dropped' }, {}, 'POST', '/asks/14/close', { status: 'Dropped' }],
    ['mc_set_stage', { project: 'Quizly', stage: 'live' }, {}, 'POST', '/projects/Quizly/stage', { stage: 'Live', confirmed: false }],
    [
      'mc_set_stage',
      { project: 'Quizly', stage: 'Killed' },
      { confirmed: true },
      'POST',
      '/projects/Quizly/stage',
      { stage: 'Killed', confirmed: true },
    ],
    [
      'mc_report',
      { project: 'pqcexpose', update: 'audit booked', next_action: 'chase' },
      {},
      'POST',
      '/projects/pqcexpose/report',
      { update: 'audit booked', next_action: 'chase' },
    ],
  ];

  it.each(cases)('%s calls the right route', async (name, args, ctx, method, path, body) => {
    const fetch = vi.fn(async () => ok({ data: { n: 1 }, message: 'Done, sir.' }));
    const w = load(fetch);
    const out = await w.JarvisTools.get(name).run('http://api', args, ctx);
    expect(out).toEqual({ ok: true, message: 'Done, sir.', data: { n: 1 } });
    const [url, init] = fetch.mock.calls[0] as any;
    expect(url).toBe('http://api/v1/mission-control' + path);
    expect(init.method).toBe(method);
    if (body === undefined) expect(init.body).toBeUndefined();
    else {
      expect(init.headers['Content-Type']).toBe('application/json');
      expect(JSON.parse(init.body)).toEqual(body);
    }
  });

  it('answers by project when exactly one ask is waiting', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(ok({ data: { asks: [{ id: 12 }], more: 0 }, message: 'One ask.' }))
      .mockResolvedValueOnce(ok({ data: { id: 12 }, message: "Recorded 'option one' against ask 12, sir." }));
    const w = load(fetch);
    const out = await w.JarvisTools.get('mc_answer_ask').run(
      'http://api',
      { project: 'PQCExpose', answer: 'option one' },
      { utterance: 'answer the PQCExpose one: option one', confirmed: true },
    );
    expect(out.message).toBe("Recorded 'option one' against ask 12, sir.");
    expect(fetch.mock.calls[0][0]).toBe(
      'http://api/v1/mission-control/asks?status=Waiting%20on%20Rob&project=PQCExpose&limit=5',
    );
    expect(fetch.mock.calls[1][0]).toBe('http://api/v1/mission-control/asks/12/answer');
  });

  it('asks which one when a project has several asks waiting, and says when there are none', async () => {
    const many = load(vi.fn(async () => ok({ data: { asks: [{ id: 13 }, { id: 14 }], more: 1 } })));
    const out = await many.JarvisTools.get('mc_answer_ask').run('x', { project: 'quizly', answer: 'yes' }, { confirmed: true });
    expect(out.ok).toBe(false);
    expect(out.message).toBe('There are 3 asks waiting on quizly: ask 13, ask 14. Which one, sir?');
    const none = load(vi.fn(async () => ok({ data: { asks: [], more: 0 } })));
    const out2 = await none.JarvisTools.get('mc_answer_ask').run('x', { project: 'quizly', answer: 'yes' }, {});
    expect(out2).toEqual({ ok: false, message: 'Nothing is waiting on you for quizly, sir.' });
  });

  it("speaks the route's detail on a 400 and a fallback otherwise", async () => {
    const w = load(async () => bad({ detail: 'That needs a yes from you first, sir.', code: 'needs_confirmation' }));
    const out = await w.JarvisTools.get('mc_set_stage').run('x', { project: 'q', stage: 'Killed' }, {});
    expect(out).toMatchObject({ ok: false, message: 'That needs a yes from you first, sir.', code: 'needs_confirmation' });
    const v = load(async () => bad({ detail: [{ msg: 'field required' }] }));
    expect((await v.JarvisTools.get('mc_report').run('x', { project: 'q' }, {})).message).toBe("Mission Control didn't take that, sir.");
  });

  it('never throws', async () => {
    const down = load(async () => {
      throw new Error('refused');
    });
    for (const name of Object.keys(KINDS)) {
      const t = down.JarvisTools.get(name);
      const out = await t.run('x', { ask_id: 1, project: 'q', stage: 'Live', answer: 'a', update: 'u' }, {});
      expect(out, name).toEqual({ ok: false, message: OFFLINE });
      await expect(t.run('x', '{not json', undefined)).resolves.toMatchObject({ ok: false });
      await expect(t.run('x', null, null)).resolves.toMatchObject({ ok: false });
    }
    const garbled = load(async () => ({ ok: true, json: async () => { throw new Error('not json'); } }));
    expect(await garbled.JarvisTools.get('mc_briefing').run('x', {}, {})).toEqual({ ok: true, message: 'Done, sir.' });
  });

  it('refuses an unknown stage without calling the server', async () => {
    const fetch = vi.fn();
    const w = load(fetch);
    const out = await w.JarvisTools.get('mc_set_stage').run('x', { project: 'q', stage: 'Exploded' }, {});
    expect(out).toEqual({ ok: false, message: "I don't know the stage Exploded, sir." });
    expect(fetch).not.toHaveBeenCalled();
  });
});
