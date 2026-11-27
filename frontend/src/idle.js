// Auto-hide for player controls (Live seek bar, SeekBar.svelte), like Netflix / YouTube. Pure, unit-tested.
// One idle timer per player: any activity (poke) shows the controls at once and restarts the timer; after
// IDLE_MS without activity they hide. Holds (pointer over a control, drag, paused, seeking, keyboard focus on
// a control) keep them up; the last hold let go restarts the timer. Mouse moves come many per frame: a shown
// bar restarts its timer at most every POKE_MS (no work per event beyond a time check).

export const IDLE_MS = 3000;
export const POKE_MS = 200;

// onShow(v): called only on a change (true = show). Options for tests: ms, now, set, clear.
export function idler(onShow, { ms = IDLE_MS, now = () => Date.now(), set = setTimeout, clear = clearTimeout } = {}) {
  let shown = false;
  let t = 0; // pending hide timer (0 = none)
  let last = -Infinity; // when the timer was last armed
  const holds = new Set();
  const out = (v) => {
    if (v === shown) return;
    shown = v;
    onShow(v);
  };
  const fire = () => {
    t = 0;
    if (!holds.size) out(false);
  };
  const arm = (d = ms) => {
    clear(t);
    t = set(fire, d);
    last = now();
  };
  return {
    get shown() {
      return shown;
    },
    // activity: show now, hide after ms idle (throttled while shown)
    poke() {
      if (shown && t && now() - last < POKE_MS) return;
      out(true);
      arm();
    },
    // hide sooner (pointer left the player); nothing while held
    soon(d) {
      if (shown) arm(Math.min(d, ms));
    },
    hold(key, on) {
      if (on) {
        if (holds.has(key)) return;
        holds.add(key);
        out(true);
      } else if (holds.delete(key) && !holds.size) arm();
    },
    dispose() {
      clear(t);
      t = 0;
      holds.clear();
    },
  };
}
