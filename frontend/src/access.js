// Who may see which Settings sections (pure, tested). The server enforces the same rule (auth.admin_only):
// with the Dispatcharr login on, only a Dispatcharr admin (user_level 10+) changes shared settings, runs the
// Data buttons (bar Clear continue watching / Clear history, which only touch the caller's own active
// profile and stay for everyone), edits profiles, manages TV devices or uses backup / restore. Everyone signed in keeps the
// Player / Layout prefs (kept in this browser), language, Account (own sessions, sign out), profile switch and
// a minimal Data section with just the two clear buttons.
// Login off, or status unknown (old server, network error): everything shows; the server still decides.

export const ADMIN_SECTIONS = ['profiles', 'providers', 'epgoff', 'data', 'backup', 'devices', 'dsync', 'reports', 'osubs', 'trakt', 'chprof', 'tvapp', 'helper'];

/** who: { enabled, user: { admin } } from /api/auth/status (session.js). */
export const isAdmin = (who) => !who || !who.enabled || !!(who.user && who.user.admin);

export const shows = (who, section) => isAdmin(who) || !ADMIN_SECTIONS.includes(section);
