// dev112: skip intro / recap / credits. Pure helpers for VodPlayer (state machine, learned intro store).
// Marks come with the probe info (info.marks, backend skipmarks.py: container chapters named Intro / Recap /
// Credits ...). 1.1.3: episodes also ask GET .../marks once (backend skipdb.py: chapters win per type, IntroDB fills
// the rest, src chapter | introdb; local data on the server, never blocks the play). Order per type: file chapters >
// IntroDB > the series + season's learned intro LENGTH (prefs skipLearn, written when the viewer presses Skip intro)
// > a plain "Skip intro" (+skipJump s, default 60) in the first 3 min. IntroDB says "no intro" (none) and nothing
// learned: no plain button. Per timeupdate this is a loop over <= 7 marks and returns an index: the player only
// touches state when that index changes. Auto-skip is off unless the profile turns it on (kids too).
export const GRACE = 5; // s: the button shows this long before a range starts
export const MANUAL_END = 180; // s: the plain / learned Skip intro shows in the first 3 min of an episode
export const MANUAL_JUMP = 60; // s (1.1.3: was 85; prefs skipJump)
export const JUMPS = [30, 45, 60, 75, 90];
export const LEARN_MAX = 200;
export const LEARN_END = 900;
export const LEARN_LEN = 300;
export const LEARN_MIN = 5;
export const ADJUST_MS = 20000; // any seek this soon after a Skip intro (back too) corrects the learned length
const TYPES = ['intro', 'recap', 'credits'];
const SRCS = ['chapter', 'introdb'];

export const learnKey = (sid, season) =>
  Number.isInteger(+sid) && +sid > 0 && season != null && Number.isInteger(+season) && +season >= 0 ? `${+sid}:${+season}` : '';

export const jumpOf = (v) => (JUMPS.includes(v) ? v : MANUAL_JUMP);

// One stored learned intro -> length (s) or 0. 1.1.3 stores the length; older Zapps stored [start, end].
export function learnLen(v) {
  let n = 0;
  if (Number.isInteger(v)) n = v;
  else if (Array.isArray(v) && v.length === 2 && Number.isInteger(v[0]) && Number.isInteger(v[1]) && v[0] >= 0 && v[1] <= LEARN_END) n = v[1] - v[0];
  return n >= LEARN_MIN && n <= LEARN_LEN ? n : 0;
}

// Marks for one play: [{type, start, end, to, src, len?, post?}] sorted by start. to = seek target (null: +len from
// where the viewer is). src chapter | introdb | learn | manual. post: a post-credits scene follows these credits.
export function plan({ marks, ep = false, key = '', learned = null, jump = MANUAL_JUMP, none = null } = {}) {
  const out = [];
  const all = Array.isArray(marks) ? marks : [];
  for (const m of all) {
    if (!m || !TYPES.includes(m.type) || !(m.end > m.start) || !(m.start >= 0)) continue;
    if (out.some((o) => o.type === m.type)) continue; // one per type (the server sends them in priority order)
    const src = SRCS.includes(m.src) ? m.src : 'chapter';
    out.push({ type: m.type, start: +m.start, end: +m.end, to: +m.end, src });
  }
  const pc = all.find((m) => m && m.type === 'postcredits' && m.end > m.start);
  const cr = out.find((m) => m.type === 'credits');
  if (pc && cr && pc.start >= cr.start) cr.post = true;
  if (ep && !out.some((m) => m.type === 'intro')) {
    const len = key && learned && typeof learned === 'object' ? learnLen(learned[key]) : 0;
    if (len) out.push({ type: 'intro', start: 0, end: MANUAL_END, to: null, len, src: 'learn' });
    else if (!(Array.isArray(none) && none.includes('intro'))) out.push({ type: 'intro', start: 0, end: MANUAL_END, to: null, len: jumpOf(jump), src: 'manual' });
  }
  return out.sort((a, b) => a.start - b.start);
}

// A new plan (the /marks answer) keeps what the viewer already used / closed, by type.
export function carryDone(oldP, oldDone, newP) {
  const types = new Set([...(oldDone || [])].map((i) => oldP[i]?.type).filter(Boolean));
  const out = new Set();
  newP.forEach((m, i) => types.has(m.type) && out.add(i));
  return out;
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

// Index of a marked intro (chapter or IntroDB) to auto-skip at t (profile "Auto-skip intro", off by default on
// every profile, kids too), or -1. Once per mark (done). Never on a learned / plain guess.
export function autoSkip(p, t, done, on) {
  if (on !== true) return -1;
  for (let i = 0; i < p.length; i++) {
    const m = p[i];
    if (SRCS.includes(m.src) && m.type === 'intro' && !done?.has(i) && t >= m.start && t < m.end - 1) return i;
  }
  return -1;
}

// Credits on an episode with a next one and Up Next on: the countdown starts when the credits start. 1.1.3: only
// for chapter credits (or with auto-skip on): IntroDB credits ask first (a Next episode button).
export const creditsUp = (m, t, next, autoNext, autoOn = false) =>
  !!(m && m.type === 'credits' && next && autoNext && t >= m.start && (m.src !== 'introdb' || autoOn === true));

// The credits button goes to the next episode (when there is one and no post-credits scene follows).
export const toNext = (m, next) => !!(m && m.type === 'credits' && next && !m.post);

// Seek target of a mark's button pressed at t.
export const target = (m, t) => (m.to == null ? t + (m.len || MANUAL_JUMP) : m.to);

// Learned intro store: a new map with key = length (int s, end - start) moved to the end, the newest LEARN_MAX
// kept; null when the range is not an intro (same rules as backend skipmarks.clean_learn).
export function learn(map, key, s, e) {
  s = Math.round(s);
  e = Math.round(e);
  if (!key || !(s >= 0) || !(e > s) || e > LEARN_END || e - s > LEARN_LEN || e - s < LEARN_MIN) return null;
  const src = map && typeof map === 'object' && !Array.isArray(map) ? map : {};
  const next = {};
  for (const k of Object.keys(src)) if (k !== key) next[k] = src[k];
  next[key] = e - s;
  const ks = Object.keys(next);
  if (ks.length > LEARN_MAX) for (const k of ks.slice(0, ks.length - LEARN_MAX)) delete next[k];
  return next;
}

export const labelKey = (type) => `vod.skip.${TYPES.includes(type) ? type : 'intro'}`;
// Button text of a mark: credits with a next episode say Next episode.
export const btnKey = (m, next) => (toNext(m, next) ? 'vod.nextEp' : labelKey(m?.type));
