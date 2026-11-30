/**
 * Auth headers for same-origin integration calls.
 *
 * Round 80: the Next.js proxy handlers under pages/api/integrations/* forward
 * the caller's Authorization header to the backend, and backend data/write
 * endpoints require it (rounds 80/80c). Components stored the JWT in
 * localStorage but never sent it on these calls, so every gated call
 * returned 401 once the proxies started reaching the live backend.
 */
export function getAuthToken(): string | null {
  if (typeof window === "undefined") return null;
  return (
    window.localStorage.getItem("auth_token") ||
    window.localStorage.getItem("token")
  );
}

export function authHeaders(
  base: Record<string, string> = {}
): Record<string, string> {
  const headers: Record<string, string> = { ...base };
  const token = getAuthToken();
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

/**
 * fetch() for authenticated backend calls — the general expiry mechanism.
 *
 * Injects the Authorization header and, on 401 (expired token, rotated
 * signing key), triggers the shared login redirect instead of letting each
 * caller surface a raw "returned 401" error. The response is still returned
 * so existing `response.ok` checks behave unchanged on other statuses.
 *
 * 403 is deliberately NOT a logout trigger: it means the session is valid
 * but the caller lacks permission (e.g. a non-admin polling
 * /api/agents/approvals/pending). Logging the user out on a permission
 * denial bounced every non-admin user to /login on every page. Same policy
 * as the axios interceptor in lib/api.ts (401 only).
 *
 * Every fetch() that sends authHeaders() should use this instead; ~20
 * integration components previously handled expiry zero times.
 */
export async function authFetch(
  input: RequestInfo | URL,
  init: RequestInit = {}
): Promise<Response> {
  const headers = new Headers(init.headers || {});
  const token = getAuthToken();
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const response = await fetch(input, { ...init, headers });
  if (response.status === 401) {
    handleSessionExpired();
  }
  return response;
}

/** Same-app return target for /login: path + query, never an absolute URL. */
export function loginCallbackPath(
  location: Pick<Location, "pathname" | "search"> = window.location,
): string {
  return `${location.pathname}${location.search}`;
}

/**
 * Clear an invalid session and bounce to /login. Raw fetch() calls bypass
 * the axios 401 interceptor in lib/api.ts (which does exactly this), so
 * fetch-based callers must invoke this themselves when the backend rejects
 * their token (401/403). No-op on auth pages to avoid a redirect loop.
 *
 * Returns true when a redirect was started so callers can bail out of
 * in-flight handlers.
 */
export function handleSessionExpired(
  location?: Pick<Location, "pathname" | "search">,
  navigate?: (url: string) => void,
): boolean {
  if (typeof window === "undefined") return false;
  const current = location ?? window.location;
  const path = current.pathname;
  if (path.startsWith("/login") || path.startsWith("/auth/")) {
    return false;
  }
  window.localStorage.removeItem("auth_token");
  window.localStorage.removeItem("token");
  const go = navigate ?? ((url: string) => {
    window.location.href = url;
  });
  go(`/login?callbackUrl=${encodeURIComponent(loginCallbackPath(current))}`);
  return true;
}

/** Resolve an existing credential only for this app's configured API origins.
 * The SDK session callback already reauthorizes the backend credential. Never
 * decode a cookie, cache authority, or substitute for explicit authorization.
 */
export async function apiRequestAuthorization(
  requestUrl: string | undefined,
  requestBase: string | undefined,
  configuredBackend: string,
  hasExplicitAuthorization: boolean,
): Promise<string | undefined> {
  if (typeof window === 'undefined' || hasExplicitAuthorization) return undefined;
  try {
    const configured = new URL(configuredBackend, window.location.origin);
    const base = new URL(requestBase || window.location.origin, window.location.origin);
    const target = /^(?:[a-z][a-z\d+.-]*:)?\/\//i.test(requestUrl || '')
      ? new URL(requestUrl!, window.location.origin)
      : new URL(`${base.href.replace(/\/$/, '')}/${(requestUrl || '').replace(/^\//, '')}`);
    if (!['http:', 'https:'].includes(target.protocol) || target.username || target.password
        || ![configured.origin, window.location.origin].includes(target.origin)
        || !target.pathname.startsWith('/api/')) return undefined;
  } catch { return undefined; }
  let legacy: string | null = null;
  try { legacy = getAuthToken(); } catch { /* Cookie-backed SDK sessions need no local storage. */ }
  if (legacy) return `Bearer ${legacy}`;
  try {
    // Client-side SDK API, outside React. It reads the existing server session;
    // the server callback, not this helper, validates backend identity.
    const { getSession } = await import('next-auth/react');
    const session = await getSession();
    const token = session?.backendToken;
    if (typeof session?.user?.id === 'string' && session.user.id
        && typeof token === 'string' && token && !/\s/.test(token)) {
      return `Bearer ${token}`;
    }
  } catch { /* Unavailable session grants no credential. */ }
  return undefined;
}
