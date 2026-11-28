// TV channel number entry (part of the TV chunk, imported by tvnav.js). Digit keys anywhere on TV (pages, the
// full-screen player; not while typing, in a dialog, menu or picker) gather a number shown top right with the
// channel it matches; OK commits now, else it commits 1.5 s after the last digit; Back cancels. The channel
// plays like a Recent chip (goChannel: Live page route, else the mini player). Nothing loads before a digit.
// dev110: the state machine is numentry.js (the web Live page uses the same).
import { numEntry, numPad } from './numentry.js';
import { D, loadData } from './data.svelte.js';
import { goChannel } from './recent.svelte.js';
import { t } from './i18n.svelte.js';

const BUSY = '[aria-modal="true"], dialog[open], [role="menu"], .tvbm, .mvpick';
const pad = numPad('tvnumpad', () => t('guide.numNone'));
const N = numEntry({
  list: () => D.channels,
  ready: () => D.loaded,
  go: goChannel,
  show: pad.show,
  hide: pad.hide,
  busy: () => !!document.querySelector(BUSY),
  load: loadData, // once per page load; Live has it already
});

export const cancel = N.cancel;
/** Window keydown (capture), before tvnav and the players. true = the key was used. */
export const numKeydown = (e, typing) => N.keydown(e, typing);
