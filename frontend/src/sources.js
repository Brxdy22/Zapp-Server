// VOD source (provider) helpers for the player (0.5 C2). Plain module, loaded only when a source fails or
// the picker opens: nothing on the play path. Server side: backend/zapp/sources.py.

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
// account id, or null = Auto (Settings order, then best)
export const pick = (base, account) => call(base, { account });
// The playing source would not play: the server marks it and picks the next. True if one is left.
export async function failed(base, account) {
  try {
    return !!(await call(base, { failed: account ?? null })).left;
  } catch {
    return false;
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
