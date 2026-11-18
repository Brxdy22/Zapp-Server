// Player sound level (dev56). Web: the last used level and mute come back at every start (zapp.volume, user
// rule: never full volume after a lower one). TV (html.tv / ZappTV): the TV shows and sets the volume itself,
// so the page has no volume UI and the media element always plays at 1.0, unmuted; the saved web level is not
// read and never written there (it stays in localStorage for the web). Muted multiview tiles and the autoplay
// fallback mute are not levels and stay as they are.
const clamp = (x) => Math.min(1, Math.max(0, x));
/** saved: zapp.volume { volume, muted } (or junk) -> the level a new playback starts at */
export function startLevel(tv, saved) {
  if (tv) return { volume: 1, muted: false };
  const v = saved && typeof saved.volume === 'number' && isFinite(saved.volume) ? clamp(saved.volume) : 0.5;
  return { volume: v, muted: !!saved?.muted };
}
/** true: a volume change is remembered (web); TV never writes zapp.volume */
export const keepsLevel = (tv) => !tv;
