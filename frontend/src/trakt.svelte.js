// dev116 (F7): Trakt watchlist ids for the title page toggle and the Catalog "Trakt watchlist" row. Same engine as
// Watch later (later.svelte.js titleList): ids fetched once on first use (title page of a linked profile), toggles
// optimistic, .gen bumps so the row refetches. Only imported by lazy chunks (Title, DashCatalog); nothing is asked
// unless P.trakt === 2 (profile linked, from GET /api/profiles).
import { titleList } from './later.svelte.js';

const l = titleList('/api/trakt/watchlist');
export const TK = l.store;
export const loadTrakt = l.load;
export const toggleTrakt = l.toggle;
