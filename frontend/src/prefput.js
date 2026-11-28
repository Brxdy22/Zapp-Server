// dev110: one profile pref change -> P.prefs at once, the server in the background (PUT /api/profiles/prefs merges
// top-level keys; profiles.py validates). Shared by night mode, A/V offset, web text size, channel order.
import { P } from './profiles.svelte.js';

export function putPref(key, value) {
  P.prefs = { ...(P.prefs || {}), [key]: value };
  return fetch('/api/profiles/prefs', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ [key]: value }),
  })
    .then((r) => r.ok)
    .catch(() => false);
}
