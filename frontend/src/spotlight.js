// Multiview spotlight: one tile drawn larger than the others. Pure helpers
// (no runes) so node --test can check them; player.svelte.js holds the state.
// -1 = no spotlight.

// Index still valid for this layout? Spotlight needs 2 or 4 tiles.
export const validSpot = (i, layout) => (Number.isInteger(i) && layout > 1 && i >= 0 && i < layout ? i : -1);

// Toggle tile i: the same tile again clears it
export const toggleSpot = (cur, i, layout) => validSpot(cur === i ? -1 : i, layout);

// Spotlight actually drawn: docked multiview and the tile has a channel
export const shownSpot = (i, layout, multi, hasCh) => (multi && hasCh && validSpot(i, layout) >= 0 ? i : -1);

// Layout change: keep the spotlight only if its tile still exists
export const spotAfterLayout = (cur, layout) => validSpot(cur, layout);

// Tile i closed / emptied: its spotlight goes too
export const spotAfterClose = (cur, i) => (cur === i ? -1 : cur);
