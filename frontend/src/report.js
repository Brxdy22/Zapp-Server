// dev139 "Report a problem": send one report (lazy chunk with ReportPick.svelte; never in the main bundle).
// Fire-and-forget: the toast shows at once, the POST runs in the background and its answer is not awaited by
// the UI (a merge, the rate limit or an offline TV changes nothing on screen). No Dispatcharr call server-side.
import { reportBody, engOf } from './report-core.js';
import { P, activeNp, activeHls } from './player.svelte.js';
import { DV } from './dvr.svelte.js';

let toastT = 0;
const KEY = 'guide.reportSent';

/** Toast "Thanks, sent" in the existing DVR toast host (App.svelte, follows a full-screen stage). */
export function thanks() {
  DV.msg = { key: KEY, vars: {} };
  clearTimeout(toastT);
  toastT = setTimeout(() => DV.msg?.key === KEY && (DV.msg = null), 3000);
}

/** The engine of cid when it is the playing channel (native / hls / web), else none. */
export const engNow = (cid) => engOf(cid, { playing: P.ch?.id ?? null, off: P.off, np: activeNp(), hls: activeHls() });

export function send(ch, kind, { note = '', tv = false, kid = false } = {}, f = fetch) {
  const body = reportBody(ch.id, kind, { note, eng: engNow(ch.id), tv, kid });
  thanks();
  return f('/api/reports', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), keepalive: true })
    .then((r) => r.ok)
    .catch(() => false);
}
