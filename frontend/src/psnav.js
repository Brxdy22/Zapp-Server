// Profile switcher menu keys (ProfileSwitch.svelte), pure and tested. The menu is a vertical list that opens
// beside the avatar button (right of it in the side rail, above it in the phone bottom bar). The arrow that
// enters it is the one pointing at it on screen (dev52: on TV Right jumped back to the page, only Down worked);
// the opposite arrow closes it back to the avatar; Up / Down walk the list (no wrap); every arrow is used up
// while it is open, so the TV spatial nav (tvnav.js) never jumps out of it.

/** The arrow pointing from the avatar (me) to the menu box (rects: left top right bottom). */
export function enterKey(me, menu) {
  if (menu.left >= me.right - 1) return 'ArrowRight';
  if (menu.right <= me.left + 1) return 'ArrowLeft';
  if (menu.bottom <= me.top + 1) return 'ArrowUp';
  return 'ArrowDown';
}
const OPP = { ArrowRight: 'ArrowLeft', ArrowLeft: 'ArrowRight', ArrowUp: 'ArrowDown', ArrowDown: 'ArrowUp' };

/** One key while the menu is open. i: focused item (-1: the avatar), n: items, enter: enterKey().
 *  -> { to: item index | -1 (avatar, menu closes) | null (stay), used } */
export function menuKey(key, i, n, enter) {
  if (!/^Arrow/.test(key) || !n) return { to: null, used: false };
  // from the avatar: the arrow toward the menu enters at the item nearest the avatar
  if (i < 0) return key === enter ? { to: enter === 'ArrowUp' ? n - 1 : 0, used: true } : { to: null, used: false };
  const back = OPP[enter];
  if (key === 'ArrowDown') return i < n - 1 ? { to: i + 1, used: true } : { to: back === key ? -1 : null, used: true };
  if (key === 'ArrowUp') return i > 0 ? { to: i - 1, used: true } : { to: back === key ? -1 : null, used: true };
  return { to: key === back ? -1 : null, used: true }; // sideways: back to the avatar, or stay
}
