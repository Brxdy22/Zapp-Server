// dev139 "Report a problem": the menu item (Guide row, live tile, TV channel list) + the open picker state.
// Tiny on purpose (main bundle): nothing runs until the item is picked. The picker (ReportPick.svelte +
// report.js, strings 'report') is its own lazy chunk, mounted by App.svelte only while RP.ch is set.
import { t } from './i18n.svelte.js';

// ch: {id, name, number} of the channel; back: the element focus returns to when the picker closes
export const RP = $state({ ch: null, back: null, n: 0 });

export function openReport(ch, back = null) {
  if (!ch || ch.id == null) return;
  RP.back = back;
  RP.ch = { id: ch.id, name: ch.name || '', number: ch.number ?? null };
  RP.n++;
}
export function closeReport() {
  RP.ch = null;
  RP.back = null;
}
/** ActMenu item: {label, run}. */
export const reportItem = (ch, back = null) => ({ label: t('guide.report'), run: () => openReport(ch, back) });
