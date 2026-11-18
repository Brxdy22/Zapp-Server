// dev58 longer EPG: local day math, day pill labels, chunk requests, the small day cache.
// Pure (no DOM, no Svelte): tested in epgwin.test.js. Times are ms since epoch; days follow the
// browser's time zone (local midnight to local midnight: 23 / 25 h on DST days).

export const H = 3600000;
export const DAYS = 7; // pills: Today + 6
export const MAX_H = 26; // server cap per request (guide.MAX_H)

/** Local midnight of the day holding t. */
export function dayStart(t) {
  const d = new Date(t);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

/** Local midnight n days after the day of `day` (calendar step, DST safe). */
export function addDays(day, n) {
  const d = new Date(day);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + n).getTime();
}

/** Hours in that local day (24, or 23 / 25 on a DST change; half-hour shifts round up). */
export const dayHours = (day) => Math.ceil((addDays(day, 1) - day) / H);

const iso = (t) => new Date(t).toISOString().replace(/\.\d{3}Z$/, 'Z');

/** The /api/guide query of one local day. */
export function dayQuery(day) {
  return `start=${encodeURIComponent(iso(day))}&hours=${dayHours(day)}`;
}

/** Today: hours from the base start (now-1 h, ms) to local midnight, when more than the 12 h first paint; else 0. */
export function todayHours(baseStart, now) {
  const h = Math.ceil((addDays(dayStart(now), 1) - baseStart) / H);
  return h > 12 ? Math.min(MAX_H, h) : 0;
}

/**
 * Day pills from today's local midnight: [{ day, label, short }]. labels: { today, tomorrow } (already
 * translated). Later days: weekday + day of month in the UI locale ("Thu 19", "jeu. 19").
 */
export function dayPills(today, locale, labels, n = DAYS) {
  // weekday + day as two parts: one {weekday, day} format reads "20 Fri" in English
  const fmt = (o) => {
    try {
      return new Intl.DateTimeFormat(locale || undefined, o);
    } catch {
      return new Intl.DateTimeFormat(undefined, o);
    }
  };
  const wk = fmt({ weekday: 'short' });
  const dn = fmt({ day: 'numeric' });
  const f = { format: (d) => `${wk.format(d)} ${dn.format(d)}` };
  const out = [];
  for (let i = 0; i < n; i++) {
    const day = addDays(today, i);
    out.push({ day, label: i === 0 ? labels.today : i === 1 ? labels.tomorrow : f.format(day) });
  }
  return out;
}

/**
 * Where "next" goes from a window ending at `end` (Right at the last programme). today: local midnight of now.
 * -> { kind: 'today', hours } (Today grows to midnight: same start, no jump), { kind: 'day', day }, or null
 * (past the last pill).
 */
export function nextTarget(end, today, view, baseStart, now, n = DAYS) {
  const tomorrow = addDays(today, 1);
  if (view == null && end < tomorrow) {
    const hours = todayHours(baseStart, now);
    if (hours && baseStart + hours * H > end) return { kind: 'today', hours };
  }
  const day = view == null ? Math.max(tomorrow, dayStart(end)) : addDays(view, 1);
  return day < addDays(today, n) ? { kind: 'day', day } : null;
}

/**
 * Small LRU of day chunks ({ at, data }). cap: TV 2, web 3. Entries older than ttl ms count as missing
 * (fetched again; the browser's ETag makes it a 304). Pure Map: the Guide holds one per mount.
 */
export class DayCache {
  constructor(cap, ttl = 30 * 60000) {
    this.cap = cap;
    this.ttl = ttl;
    this.m = new Map();
  }
  get(k, now = Date.now()) {
    const v = this.m.get(k);
    if (!v) return null;
    if (now - v.at > this.ttl) {
      this.m.delete(k);
      return null;
    }
    this.m.delete(k);
    this.m.set(k, v); // most recent last
    return v.data;
  }
  put(k, data, now = Date.now()) {
    this.m.delete(k);
    this.m.set(k, { at: now, data });
    while (this.m.size > this.cap) this.m.delete(this.m.keys().next().value);
  }
  clear() {
    this.m.clear();
  }
  get size() {
    return this.m.size;
  }
}

/** True when a guide answer has no programme at all (that day is past the EPG: pill dims). */
export const emptyGuide = (g) => !g || !g.channels || !Object.keys(g.channels).length;
