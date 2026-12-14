// dev140 "Live now + score chips": fetch + follow alerts (lazy chunk, loaded by spstate.svelte.js only once a
// status carries 'sp' while a sports surface is open or follow alerts are on). One GET /api/sports/now per new
// 'sp' rev (If-None-Match: 304 = keep), never two at once. Alerts: toast via the reminder banner (RemindToast).
import { mount } from 'svelte';
import { SP } from './spstate.svelte.js';
import { NOW_URL, nowInit, chipMap, liveCount, alertDiff, evMap, matchup } from './sports-core.js';
import { P as PR, kidOf } from './profiles.svelte.js';
import { D } from './data.svelte.js';
import { t, need } from './i18n.svelte.js';

let etag = '';
let got = null; // rev the shown data is for
let busy = false;
let again = null; // [rev, force] asked while a fetch ran
let prev = null; // cid -> Ev of the previous answer (null = first answer: seed only)
const seen = new Set(); // 'cid:kind' alerted this page life

/** Data for status rev r (force: the 30 s poll, same rev allowed: 304 is cheap). */
export async function pull(r, force = false) {
  if (!force && r === got) return;
  if (busy) return void (again = [r, force || !!again?.[1]]);
  busy = true;
  try {
    const res = await fetch(NOW_URL, nowInit(etag));
    if (res.status === 304) got = r;
    else if (res.ok) {
      const d = await res.json();
      etag = res.headers.get('ETag') || '';
      got = r;
      if (SP.has) apply(d);
    }
  } catch {
    // offline: the next status / poll tries again
  } finally {
    busy = false;
    if (again) {
      const [r2, f2] = again;
      again = null;
      if (SP.has) pull(r2, f2);
    }
  }
}

/** 'sp' gone from the status: forget the data (the next one is a fresh fetch, alerts keep their seen set). */
export function reset() {
  etag = '';
  got = null;
  if (prev) prev = new Map();
}

function apply(d) {
  const ev = Array.isArray(d?.ev) ? d.ev : [];
  SP.ok = d?.ok !== false || d?.off === true; // off (no TEAMARR_URL): no scores by choice, no outage note
  SP.ev = ev;
  SP.map = chipMap(ev, t('guide.final'));
  SP.n = liveCount(ev);
  const hits = alertDiff(prev, ev, PR.prefs?.sportsFollow, seen, { kid: !!kidOf() });
  prev = evMap(ev);
  if (hits.length) need('reminders', 'sports').then(() => hits.forEach(toast));
}

// the reminder banner (RemindToast): own instance, same look; "Switch now" plays the channel (TV: full screen)
let toasts = null;
let toastP = null;
function toast(h) {
  const e = h.ev;
  const ch = D.channels.find((c) => c.id === e.cid);
  const r = {
    k: `sp:${e.cid}:${h.kind}`,
    ch: e.cid,
    title: t(h.kind === 'start' ? 'sports.started' : 'sports.close', { g: matchup(e) }),
    name: e.name,
    text: t('sports.toastText', { n: e.num ?? ch?.number ?? '', name: e.name || ch?.name || '' }),
    logo_id: ch?.logo_id || null,
  };
  if (toasts) return toasts.add(r);
  toastP ||= import('./RemindToast.svelte').then((M) => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    toasts = mount(M.default, { target });
  });
  toastP.then(() => toasts.add(r));
}
