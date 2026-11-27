// dev91 (1.0 plan S7) Settings > EPG time offset (pure, tested): minutes per EPG source, -720..+720, 0 = none.
// The server shifts the guide once (backend guide.py); this only edits the shared setting epgOffsets.

export const MAX = 720; // same as backend settings.OFF_MAX
export const STEP = 15; // the -/+ buttons; the field takes any whole minute

/** Any input -> a whole number of minutes in -MAX..MAX (empty / junk = 0). */
export function clampOff(v) {
  const n = typeof v === 'number' ? v : Number(String(v ?? '').trim().replace(',', '.'));
  if (!Number.isFinite(n)) return 0;
  return Math.max(-MAX, Math.min(MAX, Math.round(n))) || 0; // || 0: no -0
}

/** Minutes -> "+1 h 30 min" / "−45 min" / "0" (h and min words from i18n). */
export function fmtOff(m, h = 'h', min = 'min') {
  m = clampOff(m);
  if (!m) return '0';
  const a = Math.abs(m);
  const hh = Math.floor(a / 60);
  const mm = a % 60;
  const parts = [hh ? `${hh} ${h}` : '', mm ? `${mm} ${min}` : ''].filter(Boolean).join(' ');
  return (m > 0 ? '+' : '−') + parts;
}

/** [{id, offset}] -> the epgOffsets setting: {"id": minutes}, zeros left out (0 is the default). */
export function toSetting(list) {
  const out = {};
  for (const s of list || []) {
    const m = clampOff(s.offset);
    if (m && Number.isInteger(s.id)) out[String(s.id)] = m;
  }
  return out;
}

/** One source's new offset after a -/+ step, kept in range. */
export const stepOff = (m, dir) => clampOff(clampOff(m) + dir * STEP);
