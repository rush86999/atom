/**
 * Normalize a chat session id at the API boundary.
 *
 * The backend uses sentinel values such as "new" and "unknown" in some
 * responses; neither is a real conversation id, so they must not be sent back
 * or loaded as history.
 */
export function normalizeSessionId(sessionId?: string | null): string | undefined {
  const value = typeof sessionId === 'string' ? sessionId.trim() : '';
  if (!value || value === 'new' || value === 'unknown') return undefined;
  return value;
}
