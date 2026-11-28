// dev111 (F3): live smart rows of the profile (P.prefs.smartRows, saved with putPref: P.prefs at once, the server
// in the background). Read rows() inside $derived / templates (P.prefs is state).
import { P } from './profiles.svelte.js';
import { putPref } from './prefput.js';
import { addRow, renameRow, removeRow, toggleRow, moveRow } from './smartrows.js';

export const rows = () => (Array.isArray(P.prefs?.smartRows) ? P.prefs.smartRows : []);

function put(next) {
  if (next === rows()) return Promise.resolve(true);
  return putPref('smartRows', next);
}
export const saveRow = (name, kind, f) => put(addRow(rows(), name, kind, f));
export const renameSmart = (id, name) => put(renameRow(rows(), id, name));
export const deleteSmart = (id) => put(removeRow(rows(), id));
export const toggleSmart = (id) => put(toggleRow(rows(), id));
export const moveSmart = (id, dir) => put(moveRow(rows(), id, dir));
