// VOD source (provider) helpers for the title page and the player (0.5 C2). Plain module, loaded lazily
// (title page idle, player picker, a failed source): nothing on the play path. Server side:
// backend/zapp/sources.py. An episode's pick holds for its whole series.

const call = async (base, body) => {
  const r = await fetch(`${base}/sources`, body ? {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  } : undefined);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
};

// {sources: [{account, name, ext, quality, failed}] in play order, current, pick}
export const list = (base) => call(base);

// Lists by title base, kept a minute: the title page fetches once, the player's picker opens at once.
const TTL = 60000;
const C = new Map(); // base -> {at, p: promise, d: answer once in}
const keep = (base, d) => {
  if (base.includes('/episodes/')) for (const k of [...C.keys()]) k.includes('/episodes/') && C.delete(k); // series-wide pick
  C.set(base, { at: Date.now(), p: Promise.resolve(d), d });
  if (C.size > 40) C.delete(C.keys().next().value);
  return d;
};
export function cached(base, fresh = false) {
  const h = C.get(base);
  if (!fresh && h && Date.now() - h.at < TTL) return h.p;
  const e = { at: Date.now(), p: null, d: h?.d ?? null };
  e.p = list(base).then(
    (d) => ((e.d = d), d),
    (err) => {
      if (C.get(base) === e) C.delete(base);
      throw err;
    },
  );
  C.set(base, e);
  return e.p;
}
// Last known answer (or null), no request
export const peek = (base) => C.get(base)?.d ?? null;
export const nameOf = (base, account) => peek(base)?.sources?.find((s) => s.account === account)?.name ?? '';
// account id, or null = Auto (Settings order, then best)
export const pick = async (base, account) => keep(base, await call(base, { account }));
// The playing source would not play: the server marks it and picks the next. True if one is left.
export async function failed(base, account) {
  try {
    const d = await call(base, { failed: account ?? null });
    keep(base, d);
    return !!d.left;
  } catch {
    return false;
  }
}

// Player retry loop: a new round over every source (the server clears this title's failed marks)
export async function again(base) {
  try {
    keep(base, await call(base, { again: true }));
  } catch {
    // the round goes on with the server's current choice
  }
}

// Menu keyboard: index after an arrow / Home / End key (-1: not a move key)
export function nextIndex(key, i, n) {
  if (!n) return -1;
  if (key === 'ArrowDown') return (i + 1) % n;
  if (key === 'ArrowUp') return (i - 1 + n) % n;
  if (key === 'Home') return 0;
  if (key === 'End') return n - 1;
  return -1;
}

// One entry per account (a provider can carry a title twice: keyed menus need distinct accounts); null
// accounts dropped. Order kept: the first of each account (the server's best) stays.
export function uniq(sources) {
  const seen = new Set();
  const out = [];
  for (const s of sources || []) {
    if (s?.account == null || seen.has(s.account)) continue;
    seen.add(s.account);
    out.push(s);
  }
  return out;
}

// p, or a rejection with msg after ms: a pick that never answers can not leave the picker stuck
export function within(p, ms, msg) {
  let tm;
  return Promise.race([
    p,
    new Promise((_, no) => (tm = setTimeout(() => no(new Error(msg)), ms))),
  ]).finally(() => clearTimeout(tm));
}
