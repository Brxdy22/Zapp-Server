// Login state (Dispatcharr account), filled once by main.js from /api/auth/status before the app mounts.
// A plain object: nothing reactive, nothing polled.
import { forget } from './profiles.svelte.js';

// 1.1.4-dev1 TV barebones: device = the answer came for a TV device token ({"device": true}); tv = TV mode (html.tv,
// set by index.html before any script). Either one means "not an admin" in the UI (access.js); the server decides.
export const who = {
  enabled: false,
  user: null,
  remember: false,
  device: false,
  tv: typeof document !== 'undefined' && document.documentElement.classList.contains('tv'),
};

export function setWho(s) {
  if (!s) return;
  who.enabled = !!s.enabled;
  who.user = s.user || null;
  who.remember = !!s.remember;
  who.device = !!s.device;
}

/** Sign out: the server ends the session; this browser's profile choice goes too (next person: picker). */
export async function signOut() {
  await fetch('/api/auth/logout', { method: 'POST' }).catch(() => {});
  forget();
  location.reload();
}
