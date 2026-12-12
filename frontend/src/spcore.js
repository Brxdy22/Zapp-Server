// dev140: the few sports helpers the main bundle needs (spstate.svelte.js); the rest is sports-core.js (lazy).
export const POLL_MS = 30e3; // own /now poll while a sports surface is open and the sync poll is not the 5 s auto
/** Is a sports surface wanting live data now? open = surfaces open (refcount), alerts = follow alerts on. */
export const spWant = ({ open = 0, alerts = false, visible = true } = {}) => visible && (open > 0 || !!alerts);
/** GET /api/sync URL: '?sp=1' only while wanted (renews the server lease). */
export const spUrl = (want) => (want ? '/api/sync?sp=1' : '/api/sync');
/** The store's own 30 s /now poll: only when wanted, sp present and the sync poll is not the 5 s auto one. */
export const ownPoll = ({ want = false, has = false, mode = 'auto' } = {}) => want && has && mode !== 'auto';
/** Follow alerts on: never for a kid profile; only with a non-empty follow list. */
export const alertsOn = (follow, kid) => !kid && Array.isArray(follow) && follow.length > 0;
/** sp value of a status reply: int rev or null (absent / bad = no sports data). */
export const spOfStatus = (st) => (st && Number.isFinite(st.sp) ? Math.floor(st.sp) : null);
