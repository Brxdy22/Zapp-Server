// "Open in external player" (Android TV app 0.4.0+ only: window.ZappApp.openExternal). The server mints a
// short-lived signed direct-play link for this TV (POST /api/tv/handoff, device token cookie); the app fires an
// Android VIEW intent (VLC / MX / mpv, title + resume spot). No progress sync back. Kid caps hold on the server.
const app = () => (typeof window === 'undefined' ? null : window.ZappApp);
export const canExt = () => typeof app()?.openExternal === 'function';

/** Menu item for an ActMenu list, or [] when this is not the TV app. kind 'movie' | 'episode'. */
export const extItem = (t, kind, id) => (canExt() && id > 0 ? [{ label: t('watch.external'), run: () => openExt(t, kind, id) }] : []);

export async function openExt(t, kind, id, f = fetch) {
  const a = app();
  try {
    const r = await f('/api/tv/handoff', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ kind, id }) });
    if (!r.ok) throw new Error(String(r.status));
    const d = await r.json();
    if (typeof d?.path !== 'string' || !d.path.startsWith('/api/vod/')) throw new Error('bad');
    a.openExternal(location.origin + d.path, String(d.title || ''), Math.max(0, Math.round((+d.pos || 0) * 1000)));
    return true;
  } catch {
    try {
      a?.toast?.(t('watch.externalFail'));
    } catch {}
    return false;
  }
}
