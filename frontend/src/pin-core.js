// Household PIN entry (kid profiles, Settings lock), pure and tested. The PIN (optional) is 4-6 D-pad directions
// (U D L R), so a TV remote types it with its arrows; a keyboard uses the arrow keys, a mouse / touch the four
// arrow buttons. OK (Enter) sends, Back (Escape / Backspace) takes the last one off, Back on an empty pad closes.

export const MIN = 4;
export const MAX = 6;
export const DIRS = ['U', 'L', 'R', 'D'];
export const GLYPH = { U: '↑', D: '↓', L: '←', R: '→' };
const KEYS = { ArrowUp: 'U', ArrowDown: 'D', ArrowLeft: 'L', ArrowRight: 'R', Up: 'U', Down: 'D', Left: 'L', Right: 'R' };

export const valid = (seq) => typeof seq === 'string' && seq.length >= MIN && seq.length <= MAX && /^[UDLR]+$/.test(seq);

/** One key on the pad: { seq, act } with act 'add' | 'del' | 'ok' | 'close' | null (key not for the pad).
 *  'ok' only when the sequence is long enough; a 7th direction is dropped. */
export function step(seq, key) {
  const d = KEYS[key];
  if (d) return seq.length >= MAX ? { seq, act: null, used: true } : { seq: seq + d, act: 'add', used: true };
  if (key === 'Enter' || key === ' ') return { seq, act: valid(seq) ? 'ok' : null, used: true };
  if (key === 'Escape' || key === 'Backspace' || key === 'GoBack' || key === 'BrowserBack')
    return seq ? { seq: seq.slice(0, -1), act: 'del', used: true } : { seq, act: 'close', used: true };
  return { seq, act: null, used: false };
}

/** A key sequence (list of event.key values) -> the final PIN state (tests, and replaying a typed run). */
export const run = (keys, seq = '') => keys.reduce((s, k) => step(s, k).seq, seq);

/** Answer of a PIN call -> { ok, wait (s), bad } (403 bad_pin, 429 with wait / Retry-After). */
export function answer(status, body, retry) {
  if (status >= 200 && status < 300) return { ok: true, wait: 0, bad: false };
  if (status === 429) return { ok: false, wait: Number(body?.wait) || Number(retry) || 5, bad: false };
  return { ok: false, wait: 0, bad: body?.code === 'bad_pin' || status === 403 };
}

/** POST a PIN call; -> { ok, wait, bad, net? }. */
export async function pinPost(url, body) {
  try {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    return answer(r.status, await r.json().catch(() => null), r.headers.get('retry-after'));
  } catch {
    return { ok: false, wait: 0, bad: false, net: true };
  }
}
