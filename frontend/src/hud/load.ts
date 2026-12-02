// Loads the HUD's plain browser scripts (frontend/public/*.js, written as IIFEs
// that attach to `window`) into a fake window, so they can be tested under node
// without jsdom. Each call gets a fresh window unless one is passed in.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

export type FakeWindow = Record<string, any>;

const PUBLIC = join(__dirname, '..', '..', 'public');

export function loadHud(files: string[], win: FakeWindow = {}): FakeWindow {
  for (const f of files) {
    const src = readFileSync(join(PUBLIC, f), 'utf8');
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    new Function('window', 'fetch', 'WebSocket', src)(win, win.fetch, win.WebSocket);
  }
  return win;
}
