import { signIn } from "next-auth/react";

const GENERIC_NETWORK_ERROR =
  "Unable to connect to the server. Please check your internet connection and try again.";

const GENERIC_LOGIN_ERROR = "Invalid email or password";
const INVALID_LOGIN_FORM_ERROR =
  "Please check your sign-in details and try again.";

function getLoginErrorMessage(detail: unknown): string {
  if (typeof detail === "string") {
    return detail.trim().length > 0 ? detail : GENERIC_LOGIN_ERROR;
  }
  if (Array.isArray(detail)) {
    return INVALID_LOGIN_FORM_ERROR;
  }
  return GENERIC_LOGIN_ERROR;
}

function getApiBase(): string {
  return (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/$/, "");
}

export function getNetworkErrorMessage(
  pageUrl: URL | string | null | undefined,
  apiBase: string | null | undefined
): string {
  if (!pageUrl) return GENERIC_NETWORK_ERROR;

  let page: URL;
  try {
    page = pageUrl instanceof URL ? pageUrl : new URL(pageUrl);
  } catch {
    return GENERIC_NETWORK_ERROR;
  }

  let apiHostname: string | null = null;
  if (apiBase) {
    try {
      apiHostname = new URL(apiBase, page.origin).hostname.toLowerCase();
    } catch {
      apiHostname = null;
    }
  }

  const pageHostname = page.hostname.toLowerCase();

  if (pageHostname === "127.0.0.1" && apiHostname === "localhost") {
    // Build a safe origin from URL parts only: never echo credentials,
    // query parameters, fragments, or any redirect target from the page URL.
    const protocol = page.protocol === "https:" ? "https:" : "http:";
    const port = page.port ? `:${page.port}` : "";
    return `This app is open at 127.0.0.1 but the API uses localhost. Open ${protocol}//localhost${port} instead.`;
  }

  if (pageHostname === "localhost" && apiHostname === "localhost") {
    return "Check your private connection and make sure the local app is running.";
  }

  return GENERIC_NETWORK_ERROR;
}

export type BackendLoginResponse = {
  access_token: string;
  token_type: string;
  two_factor_required?: boolean;
  detail?: string;
};

export async function loginWithBackend(
  email: string,
  password: string,
  totpCode?: string
): Promise<BackendLoginResponse> {
  // Network failures (offline, DNS, connection refused) reject the fetch
  // with a raw TypeError ("Failed to fetch"). Surfacing that verbatim to
  // users is unhelpful — map it to a friendly message instead. The login
  // form renders this error in data-testid="login-error-message".
  let response: Response;
  try {
    response = await fetch(`${getApiBase()}/api/auth/login`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({
        username: email,
        password,
        ...(totpCode ? { totp_code: totpCode } : {}),
      }),
    });
  } catch {
    const pageUrl =
      typeof window !== "undefined" && window.location
        ? window.location.href
        : null;
    throw new Error(getNetworkErrorMessage(pageUrl, getApiBase()));
  }

  const data = await response.json().catch(() => ({}));

  if (!response.ok) {
    throw new Error(getLoginErrorMessage(data?.detail));
  }

  if (data.two_factor_required) {
    return data;
  }

  if (!data.access_token) {
    throw new Error("Login response did not include an access token");
  }

  return data;
}

/**
 * Bridge an already-issued backend bearer into the installed NextAuth SDK
 * session. NextAuth's Credentials provider validates that same bearer at the
 * canonical backend /api/auth/me and the SDK owns every session cookie.
 * Call this only after a successful backend login/registration and before raw
 * auth_token persistence, toasts or navigation.
 */
export async function establishWebSession(backendToken: unknown): Promise<void> {
  if (typeof backendToken !== "string" || backendToken.length === 0 || /\s/.test(backendToken)) {
    throw new Error("Unable to establish a secure web session. Please sign in again.");
  }

  let result;
  try {
    result = await signIn("credentials", { backendToken, redirect: false });
  } catch {
    throw new Error("Unable to establish a secure web session. Please sign in again.");
  }

  if (!result || result.ok !== true || result.error) {
    throw new Error("Unable to establish a secure web session. Please sign in again.");
  }
}

export function persistBackendToken(token: string, email?: string) {
  if (typeof window === "undefined") return;

  localStorage.removeItem("atom_explicit_logout");
  localStorage.setItem("auth_token", token);
  localStorage.setItem("token", token);
  // Sidebar/profile identity fallback for direct backend API sessions.
  if (email) localStorage.setItem("user_email", email);
  document.cookie = `auth_token=${token}; path=/; max-age=86400; SameSite=Lax`;
  // Never write next-auth.session-token (or its Secure/chunked variants): the
  // installed NextAuth SDK owns and encrypts those cookies.
}
