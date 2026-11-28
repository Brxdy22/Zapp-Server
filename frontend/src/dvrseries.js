// dev103 DVR S7: the series dialog's state machine (pure, lazy: only DvrDialog.svelte imports it).
// Create: mode New episodes (default) / All, a preview (count + next shows) per mode; no Create without a title (the
// player learns it from the preview) or when the guide has no data / no programme. Stop: "also remove upcoming" on.
// Cancel is the default focus (DEFAULT_FOCUS.series); Esc / Back = Cancel; a finished dialog ignores late presses.
import { DEFAULT_FOCUS } from './dvrcore.js';

export function seriesInit(data) {
  return { kind: 'series', data, focus: DEFAULT_FOCUS.series, done: null, mode: 'new', upcoming: true, prev: null, title: data?.title || '' };
}
/** A series dialog may create: a title and a preview that did not say "no guide data" / "no programme". */
export const seriesCan = (st) => !!st?.title && !(st.prev && (st.prev.epg === false || st.prev.none));
export function seriesStep(st, ev, arg) {
  if (!st || st.done) return st;
  if (ev === 'mode') return arg === 'new' || arg === 'all' ? { ...st, mode: arg, prev: arg === st.mode ? st.prev : null } : st;
  if (ev === 'upcoming') return { ...st, upcoming: !st.upcoming };
  if (ev === 'preview') return { ...st, prev: arg, title: st.title || arg?.title || '' };
  if (ev === 'answer') {
    if (arg === 'cancel') return { ...st, done: 'cancel' };
    if (st.data?.stop) return arg === 'stop' ? { ...st, done: 'stop' } : st;
    return arg === 'create' && seriesCan(st) ? { ...st, done: 'create' } : st;
  }
  if (ev === 'close') return { ...st, done: 'cancel' };
  return st;
}
