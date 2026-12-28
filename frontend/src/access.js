// Who may see which Settings sections (pure, tested). The server enforces the same rule (auth.admin_only):
// with the Dispatcharr login on, only a Dispatcharr admin (user_level 10+) changes shared settings, runs the
// Data buttons (bar Clear continue watching / Clear history, which only touch the caller's own active
// profile and stay for everyone), edits profiles, manages TV devices or uses backup / restore. Everyone signed in keeps the
// Player / Layout prefs (kept in this browser), language, Account (own sessions, sign out), profile switch and
// a minimal Data section with just the two clear buttons.
// Login off, or status unknown (old server, network error): everything shows; the server still decides.

export const ADMIN_SECTIONS = ['profiles', 'providers', 'epgoff', 'data', 'backup', 'devices', 'dsync', 'reports', 'health', 'osubs', 'trakt', 'chprof', 'tvapp', 'helper'];

// 1.1.4-dev1 TV barebones: a TV is never an admin in the UI. Its device token gets {"enabled": false, "device": true}
// from /api/auth/status (which used to read as "login off = admin": admin cards on the TV, then 403 from the server),
// and TV mode (who.tv, html.tv) counts the same, so a TV browser signed in as an admin still gets the lean TV UI.
// Admin work (Server tab, provider order, profiles editor, sync, Data tools, content editors, TVs) is web only.

/** who: { enabled, user: { admin }, device?, tv? } from /api/auth/status (session.js). */
export const isAdmin = (who) => !(who && (who.device || who.tv)) && (!who || !who.enabled || !!(who.user && who.user.admin));

export const shows = (who, section) => isAdmin(who) || !ADMIN_SECTIONS.includes(section);
