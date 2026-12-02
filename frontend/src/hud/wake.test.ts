import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Loads frontend/public/jarvis-wake.js into a fake window, the same way the
// other HUD scripts are tested (no jsdom). Kept local so this file stands alone.
const SRC = readFileSync(join(__dirname, '..', '..', 'public', 'jarvis-wake.js'), 'utf8');

class FakeSocket {
  static instances: FakeSocket[] = [];
  readyState = 0;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {
    FakeSocket.instances.push(this);
  }
  send(s: string) {
    this.sent.push(s);
  }
  close() {
    this.readyState = 3;
    this.onclose?.();
  }
  // test helpers
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  fail() {
    this.readyState = 3;
    this.onerror?.();
    this.onclose?.();
  }
  push(msg: unknown) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
}

const last = () => FakeSocket.instances[FakeSocket.instances.length - 1];

function load() {
  const win: Record<string, any> = { WebSocket: FakeSocket };
  new Function('window', 'fetch', 'WebSocket', SRC)(win, win.fetch, win.WebSocket);
  return win.JarvisWake;
}

beforeEach(() => {
  FakeSocket.instances = [];
  vi.useFakeTimers();
});
afterEach(() => vi.useRealTimers());

describe('JarvisWake', () => {
  it('connects to the sidecar events socket', () => {
    const W = load();
    W.connect(() => {}, () => {});
    expect(FakeSocket.instances).toHaveLength(1);
    expect(last().url).toBe('ws://127.0.0.1:8732/events');
  });

  it('is unavailable until the socket opens, and available while it is open', () => {
    const W = load();
    expect(W.available).toBe(false);
    W.connect(() => {}, () => {});
    expect(W.available).toBe(false);
    last().open();
    expect(W.available).toBe(true);
  });

  it('reports available=false after a failed connection', () => {
    const W = load();
    const onStatus = vi.fn();
    W.connect(() => {}, onStatus);
    last().fail();
    expect(W.available).toBe(false);
    expect(onStatus).toHaveBeenLastCalledWith(expect.objectContaining({ available: false }));
  });

  it('reconnects with backoff, capped at 10 seconds', () => {
    const W = load();
    W.connect(() => {}, () => {});
    const gaps: number[] = [];
    for (let i = 0; i < 9; i++) {
      const before = FakeSocket.instances.length;
      last().fail();
      // find the smallest delay (ms) at which a new socket appears
      let waited = 0;
      while (FakeSocket.instances.length === before && waited < 20000) {
        vi.advanceTimersByTime(100);
        waited += 100;
      }
      gaps.push(waited);
    }
    expect(gaps[0]).toBeLessThan(gaps[2]);
    expect(Math.max(...gaps)).toBeLessThanOrEqual(10000);
    expect(gaps[gaps.length - 1]).toBeGreaterThanOrEqual(9000);
    expect(gaps[gaps.length - 1]).toBe(gaps[gaps.length - 2]); // settled at the cap
  });

  it('resets the backoff after a successful open', () => {
    const W = load();
    W.connect(() => {}, () => {});
    for (let i = 0; i < 5; i++) {
      last().fail();
      vi.advanceTimersByTime(10000);
    }
    last().open();
    last().fail();
    const before = FakeSocket.instances.length;
    vi.advanceTimersByTime(1000);
    expect(FakeSocket.instances.length).toBe(before + 1);
  });

  it('calls onWake once with the event on a wake message', () => {
    const W = load();
    const onWake = vi.fn();
    W.connect(onWake, () => {});
    last().open();
    const ev = { type: 'wake', score: 0.91, threshold: 0.5, t_detect: 1764673200123.4 };
    last().push(ev);
    expect(onWake).toHaveBeenCalledTimes(1);
    expect(onWake).toHaveBeenCalledWith(ev);
  });

  it('ignores pong, malformed and unknown messages without throwing', () => {
    const W = load();
    const onWake = vi.fn();
    W.connect(onWake, () => {});
    last().open();
    last().push({ type: 'pong' });
    last().push({ type: 'something-else' });
    last().onmessage?.({ data: 'not json' });
    expect(onWake).not.toHaveBeenCalled();
  });

  it('passes mic status messages to onStatus', () => {
    const W = load();
    const onStatus = vi.fn();
    W.connect(() => {}, onStatus);
    last().open();
    last().push({ type: 'status', mic: 'busy' });
    expect(onStatus).toHaveBeenLastCalledWith(
      expect.objectContaining({ available: true, mic: 'busy' }),
    );
  });

  it('sends speaking on and off when told', () => {
    const W = load();
    W.connect(() => {}, () => {});
    last().open();
    W.speaking(true);
    W.speaking(false);
    expect(last().sent.map((s) => JSON.parse(s))).toEqual([
      { type: 'speaking', on: true },
      { type: 'speaking', on: false },
    ]);
  });

  it('does not throw when speaking() is called with no connection', () => {
    const W = load();
    expect(() => W.speaking(true)).not.toThrow();
    W.connect(() => {}, () => {});
    expect(() => W.speaking(false)).not.toThrow();
  });

  it('resends a raised speaking flag after a reconnect', () => {
    const W = load();
    W.connect(() => {}, () => {});
    last().open();
    W.speaking(true);
    last().fail();
    vi.advanceTimersByTime(10000);
    last().open();
    expect(last().sent.map((s) => JSON.parse(s))).toEqual([{ type: 'speaking', on: true }]);
  });

  it('refreshes speaking on a heartbeat so the sidecar does not time it out', () => {
    const W = load();
    W.connect(() => {}, () => {});
    last().open();
    W.speaking(true);
    vi.advanceTimersByTime(21000);
    const on = last().sent.map((s) => JSON.parse(s)).filter((m) => m.on === true);
    expect(on.length).toBeGreaterThanOrEqual(2);
    W.speaking(false);
    const count = last().sent.length;
    vi.advanceTimersByTime(60000);
    expect(last().sent.length).toBe(count);
  });
});
