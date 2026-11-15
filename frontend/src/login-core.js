// Pure helpers of the sign-in page and Settings > Account (tested in login-core.test.js).

const MSG = { bad_credentials: 'login.wrong', forbidden: 'login.forbidden', unreachable: 'login.upstream' };

/** i18n key for a failed POST /api/auth/login answer (429 is handled by the caller's countdown). */
export function errKey(status, code) {
  if (MSG[code]) return MSG[code];
  if (status === 403) return 'login.forbidden';
  if (status >= 500) return 'login.upstream';
  return 'login.wrong';
}

/** Seconds to wait after a 429: body "wait", else Retry-After, else 5; at least 1. */
export function waitOf(body, retryAfter) {
  const s = Math.ceil(Number(body?.wait) || Number(retryAfter) || 5);
  return Math.max(1, s);
}

/** "Firefox · Linux" style label from a stored user agent; '' when there is none. No parsing library. */
export function agentLabel(ua) {
  if (!ua) return '';
  const b = /Edg\//.test(ua)
    ? 'Edge'
    : /OPR\//.test(ua)
      ? 'Opera'
      : /Firefox\//.test(ua)
        ? 'Firefox'
        : /Chrome\//.test(ua)
          ? 'Chrome'
          : /Safari\//.test(ua)
            ? 'Safari'
            : ua.split(/[ /]/)[0];
  const os = /Android/.test(ua)
    ? 'Android'
    : /iPhone|iPad/.test(ua)
      ? 'iOS'
      : /Windows/.test(ua)
        ? 'Windows'
        : /Mac OS X/.test(ua)
          ? 'macOS'
          : /CrOS/.test(ua)
            ? 'ChromeOS'
            : /Linux/.test(ua)
              ? 'Linux'
              : '';
  return os ? `${b} · ${os}` : b;
}
