// Channel number entry, pure (moved out of tvnav-core.js in dev110 so the web Live page shares it without the TV
// chunk). numKey: a remote / keypad digit key ('0'-'9'), else null. numPush: the typed digits plus one, at most
// `max` (older ones drop). numFind: the channel whose number equals the digits as a number ("07" = 7, "101" =
// 101 = 101.0), first in list order, else null.
export const numKey = (key) => (typeof key === 'string' && /^[0-9]$/.test(key) ? key : null);
export const numPush = (buf, d, max = 5) => (buf + d).slice(-max);
export function numFind(list, digits) {
  if (!digits || !list) return null;
  const n = +digits;
  for (const c of list) if (c.number != null && c.number !== '' && +c.number === n) return c;
  return null;
}
