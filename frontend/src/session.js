// Login state (Dispatcharr account), filled once by main.js from /api/auth/status before the app mounts.
// A plain object: nothing reactive, nothing polled.
import { forget } from './profiles.svelte.js';

export const who = { enabled: false, user: null, remember: false };

export function setWho(s) {
  if (!s) return;
  who.enabled = !!s.enabled;
  who.user = s.user || null;
  who.remember = !!s.remember;
}

/** Sign out: the server ends the session; this browser's profile choice goes too (next person: picker). */
export async function signOut() {
  await fetch('/api/auth/logout', { method: 'POST' }).catch(() => {});
  forget();
  location.reload();
}
