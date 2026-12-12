// dev140 "Live now + score chips": the tiny static part (main bundle). Guide / ChanList / LiveNow read SP; the
// sync poll (data.svelte.js) hands every status 'sp' to spSync() and asks spQuery() for its URL. The fetch /
// alert logic is the lazy sports.svelte.js, loaded only once a status carries 'sp' while a sports surface is open
// (or follow alerts are on). No 'sp' = nothing loads, nothing is fetched, chips and the Live now pill are gone.
// Surfaces: spOpen() (refcount) from the guide (Live page), the TV channel list and the Live now view.
import { spWant, spUrl, ownPoll, alertsOn, spOfStatus, POLL_MS } from './spcore.js';
import { P as PR, kidOf } from './profiles.svelte.js';

// map: cid -> {txt, fin, close} (chips), ev: Ev list of the last /now answer, has: status carries 'sp',
// n: Live now count (not final), ok: Teamarr map reachable
// (raw: replaced whole on each answer, never mutated: no deep proxies)
class Sp {
  map = $state.raw({});
  ev = $state.raw([]);
  has = $state(false);
  n = $state(0);
  ok = $state(true);
}
export const SP = new Sp();

let open = 0;
let rev = null; // last 'sp' of the status (null = absent)
let mode = 'auto'; // sync poll mode (data.svelte.js poll)
let mod = null;
let pollT = 0;
const load = () => (mod ||= import('./sports.svelte.js'));
const visible = () => typeof document === 'undefined' || document.visibilityState === 'visible';
const alerts = () => alertsOn(PR.prefs?.sportsFollow, !!kidOf());
const want = () => spWant({ open, alerts: alerts(), visible: visible() });

/** GET /api/sync URL for the status poll ('?sp=1' only while a sports surface is open and the tab visible). */
export const spQuery = () => spUrl(want());

function pull(force = false) {
  if (rev == null || !want()) return;
  const r = rev;
  load().then((m) => m.pull(r, force)).catch(() => {});
}

/** Every status reply: its 'sp' (int rev) or undefined. */
export function spSync(sp) {
  const v = spOfStatus({ sp });
  rev = v;
  if (v == null) {
    if (SP.has) {
      SP.has = false;
      SP.map = {};
      SP.ev = [];
      SP.n = 0;
      mod?.then((m) => m.reset()).catch(() => {});
    }
  } else {
    SP.has = true;
    pull();
  }
  timer();
}

/** Sync poll mode ('auto' = the 5 s poll carries 'sp'; else the store polls /now itself every 30 s). */
export function spMode(m) {
  if (m === mode) return;
  mode = m;
  timer();
}

function timer() {
  const on = ownPoll({ want: open > 0 || alerts(), has: rev != null, mode });
  if (on === !!pollT) return;
  clearInterval(pollT);
  pollT = on ? setInterval(() => visible() && pull(true), POLL_MS) : 0;
}

/** A sports surface opens: data now (when 'sp' is known), returns its close. */
export function spOpen() {
  pull(open++ === 0); // first surface: a fresh look (304 when nothing changed; renews the lease)
  timer();
  let done = false;
  return () => {
    if (done) return;
    done = true;
    open = Math.max(0, open - 1);
    timer();
  };
}
