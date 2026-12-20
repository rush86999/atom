import { resolveConfiguredBackend } from './web-auth-config';

const LOCAL_BACKEND_FALLBACK = 'http://127.0.0.1:8000';

/**
 * Resolve the accounting proxy backend for one request.
 *
 * BACKEND_URL is the runtime deployment origin and must win over public
 * aliases that next.config.js may inline at build time. Without it, retain
 * the existing non-Compose aliases and localhost fallback.
 */
export function resolveAccountingBackend(): string {
  if (process.env.BACKEND_URL) {
    return resolveConfiguredBackend();
  }

  const fallback =
    process.env.PYTHON_API_SERVICE_BASE_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    LOCAL_BACKEND_FALLBACK;
  return fallback.replace(/\/+$/, '');
}
