// Household PIN entry (kid profiles, Settings lock), pure and tested. The PIN (optional) is 4-6 D-pad directions
// (U D L R), so a TV remote types it with its arrows; a keyboard uses the arrow keys, a mouse / touch the four
// arrow buttons. OK (Enter) sends, Back (Escape / Backspace) takes the last one off, Back on an empty pad closes.

export const MIN = 4;
export const GUARD = 250; // ms after a pad opens: an OK then is the one that opened it (PinPad eats it)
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

/** OK on a full entry. confirm: the first entry is kept and the pad asks again; the repeat must match.
 *  -> { act: 'none' (too short) | 'again' | 'nomatch' | 'send', first (kept first entry), pin (to send) } */
export function entry(seq, first, confirm) {
  if (!valid(seq)) return { act: 'none', first, pin: null };
  if (confirm && !first) return { act: 'again', first: seq, pin: null };
  if (confirm && first !== seq) return { act: 'nomatch', first: '', pin: null };
  return { act: 'send', first, pin: seq };
}

/** A key sequence (list of event.key values) -> the final PIN state (tests, and replaying a typed run). */
export const run = (keys, seq = '') => keys.reduce((s, k) => step(s, k).seq, seq);

/** Answer of a PIN call -> { ok, wait (s), bad } (403 bad_pin, 429 with wait / Retry-After). */
export function answer(status, body, retry) {
  if (status >= 200 && status < 300) return { ok: true, wait: 0, bad: false };
  if (status === 429) return { ok: false, wait: Number(body?.wait) || Number(retry) || 5, bad: false };
  // bad: a wrong PIN only (code bad_pin). Any other 403 (a TV device token on an admin route: code 'device';
  // not admin; kid profile) is not a wrong PIN: code says what it was (dev52: the TV showed "Wrong PIN").
  if (status === 403 && (!body?.code || body.code === 'bad_pin')) return { ok: false, wait: 0, bad: true };
  return { ok: false, wait: 0, bad: false, ...(body?.code ? { code: body.code } : {}) };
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
