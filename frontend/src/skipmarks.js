// dev112 (F4): skip intro / recap / credits. Pure helpers for VodPlayer (state machine, learned intro store).
// Marks come with the probe info (info.marks, backend skipmarks.py: container chapters named Intro / Recap /
// Credits ...). Episodes without a chapter intro: the series + season's learned intro (prefs skipLearn, written when
// the viewer presses Skip intro), else a plain "Skip intro" (+85 s) in the first 3 min. Per timeupdate this is a
// loop over <= 7 marks and returns an index: the player only touches state when that index changes.
export const GRACE = 5; // s: the button shows this long before a range starts
export const MANUAL_END = 180; // s: the plain Skip intro shows in the first 3 min of an episode
export const MANUAL_JUMP = 85; // s
export const LEARN_MAX = 200;
export const LEARN_END = 900;
export const LEARN_LEN = 300;
export const ADJUST_MS = 20000; // a seek this soon after a Skip intro corrects the learned end
const TYPES = ['intro', 'recap', 'credits'];

export const learnKey = (sid, season) =>
  Number.isInteger(+sid) && +sid > 0 && season != null && Number.isInteger(+season) && +season >= 0 ? `${+sid}:${+season}` : '';

// Marks for one play: [{type, start, end, to, src: chapter | learn | manual}] sorted by start. to = seek target
// (null: +MANUAL_JUMP from where the viewer is).
export function plan({ marks, ep = false, key = '', learned = null } = {}) {
  const out = [];
  for (const m of Array.isArray(marks) ? marks : []) {
    if (!m || !TYPES.includes(m.type) || !(m.end > m.start) || !(m.start >= 0)) continue;
    out.push({ type: m.type, start: +m.start, end: +m.end, to: +m.end, src: 'chapter' });
  }
  if (ep && !out.some((m) => m.type === 'intro')) {
    const l = key && learned && Array.isArray(learned[key]) ? learned[key] : null;
    if (l && l[1] > l[0]) out.push({ type: 'intro', start: Math.max(0, l[0] - 10), end: l[1], to: l[1], src: 'learn' });
    else out.push({ type: 'intro', start: 0, end: MANUAL_END, to: null, src: 'manual' });
  }
  return out.sort((a, b) => a.start - b.start);
}

// Index of the mark whose button shows at t (GRACE before start .. end), or -1. done: indexes already used / closed.
export function showing(p, t, done) {
  if (!(t >= 0)) return -1;
  for (let i = 0; i < p.length; i++) {
    const m = p[i];
    if (done?.has(i)) continue;
    if (t >= m.start - GRACE && t < m.end - 0.5) return i;
  }
  return -1;
}

// Index of a chapter intro to auto-skip at t (Settings "Auto-skip intro"), or -1. Once per mark (done).
export function autoSkip(p, t, done, on) {
  if (!on) return -1;
  for (let i = 0; i < p.length; i++) {
    const m = p[i];
    if (m.src === 'chapter' && m.type === 'intro' && !done?.has(i) && t >= m.start && t < m.end - 1) return i;
  }
  return -1;
}

// Credits on an episode with a next one and Up Next on: the countdown starts when the credits start.
export const creditsUp = (m, t, next, autoNext) => !!(m && m.type === 'credits' && next && autoNext && t >= m.start);

// Seek target of a mark's button pressed at t.
export const target = (m, t) => (m.to == null ? t + MANUAL_JUMP : m.to);

// Learned intro store: a new map with key = [s, e] (ints) moved to the end, the newest LEARN_MAX kept; null when
// the range is not an intro (same rules as backend skipmarks.clean_learn).
export function learn(map, key, s, e) {
  s = Math.round(s);
  e = Math.round(e);
  if (!key || !(s >= 0) || !(e > s) || e > LEARN_END || e - s > LEARN_LEN) return null;
  const src = map && typeof map === 'object' && !Array.isArray(map) ? map : {};
  const next = {};
  for (const k of Object.keys(src)) if (k !== key) next[k] = src[k];
  next[key] = [s, e];
  const ks = Object.keys(next);
  if (ks.length > LEARN_MAX) for (const k of ks.slice(0, ks.length - LEARN_MAX)) delete next[k];
  return next;
}

export const labelKey = (type) => `vod.skip.${TYPES.includes(type) ? type : 'intro'}`;
