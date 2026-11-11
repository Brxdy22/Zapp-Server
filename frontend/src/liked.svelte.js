// Liked titles (thumbs up): local list, /api/vod/liked, never synced. Same store as Watch later.
import { titleList } from './later.svelte.js';

const liked = titleList('/api/vod/liked');
export const LK = liked.store;
export const loadLiked = liked.load;
export const toggleLiked = liked.toggle;
