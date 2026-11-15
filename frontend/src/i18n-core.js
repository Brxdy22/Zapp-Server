// Pure i18n helpers (no runes, no Vite): used by i18n.svelte.js, tested by i18n.test.js.
// A catalogue is flattened ONCE per locale into a Map of dot keys, so a lookup is one Map.get.
const RE = /\{(\w+)\}/g;

export function flat(o, p = '', out = new Map()) {
  for (const k in o) {
    const v = o[k];
    const key = p ? p + '.' + k : k;
    if (v && typeof v === 'object') flat(v, key, out);
    else out.set(key, String(v));
  }
  return out;
}

// {name} interpolation, only when vars are given (no regex on the plain path). Unknown names stay as-is.
export const fill = (s, vars) => (vars ? s.replace(RE, (m, k) => (vars[k] ?? m)) : s);

// cur: Map of the current locale (null for English), base: English Map. Fallback: cur -> English -> key.
// miss(key) (optional) runs only when both miss: a string it returns ('' while an English chunk loads) wins
// over the raw key; undefined means "really missing" and the key shows.
export function tr(cur, base, key, vars, miss) {
  const s = cur?.get(key) ?? base.get(key);
  return s === undefined ? (miss?.(key) ?? key) : fill(s, vars);
}

// Plural: key.<category> then key.other, per catalogue, current locale first. {count} always provided.
export function trp(cur, base, rules, baseRules, key, count, vars, miss) {
  const s =
    (cur && (cur.get(key + '.' + rules.select(count)) ?? cur.get(key + '.other'))) ??
    base.get(key + '.' + baseRules.select(count)) ??
    base.get(key + '.other');
  return s === undefined ? (miss?.(key) ?? key) : fill(s, vars ? { count, ...vars } : { count });
}
