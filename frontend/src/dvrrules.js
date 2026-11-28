// dev103 DVR S7: series rule writes + the dialog's preview (lazy: only DvrDialog.svelte and Recordings.svelte
// import it, so the main bundle carries only the guide's rule lookup). Same in-flight guard and toast host as every
// other DVR write (dvr.svelte.js), optimistic: the guide menu changes on the answer, not at the next header.
import { _dv } from './dvr.svelte.js';
import { DV } from './dvr.svelte.js';
import { isDiskLow, diskInfo } from './dvrcore.js';

const { call, guarded, failed, flash, refresh, rpAdd, rpGone, busy, openDlg } = _dv;

export const previewRule = (body) => call('POST', '/api/dvr/rules/preview', body);

/** Create a rule (server: same title + mode + channel = that rule), then Dispatcharr books its shows. */
export const createRule = (body) =>
  guarded(`rule:${body.ch}:${String(body.title).toLowerCase()}`, async () => {
    const r = await call('POST', '/api/dvr/rules', body);
    if (isDiskLow(r)) {
      // dev104 S8: low disk: the disk dialog asks; "Record anyway" re-sends with confirm_disk
      DV.msg = null;
      openDlg('disk', { ...diskInfo(r.d), rule: body });
      return 'disk';
    }
    if (!r.ok) return failed(r);
    const it = r.d?.rule;
    if (it?.id) rpAdd(it);
    flash(r.d?.existing ? 'dvr.toast.ruleExists' : 'dvr.toast.ruleOn', { title: it?.title || body.title, n: r.d?.scheduled || 0 });
    refresh(); // its new rows: red dots
    return r.d?.existing ? 'existing' : 'ok';
  });

/** Delete a rule; upcoming: its scheduled rows go too (hand recordings and finished ones always stay). */
export const deleteRule = (id, upcoming = true) =>
  guarded(`rule:${id}`, async () => {
    const r = await call('DELETE', `/api/dvr/rules/${encodeURIComponent(id)}?upcoming=${upcoming ? 1 : 0}`);
    if (!r.ok) return failed(r);
    rpGone(id);
    flash('dvr.toast.ruleOff', { n: r.d?.removed || 0 });
    refresh();
    return 'ok';
  });
export const ruleBusy = (id) => (DV.busy, busy.has(`rule:${id}`));
