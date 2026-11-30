import { useCallback, useEffect, useRef, useState } from 'react';
import { feedbackOperationId, FeedbackOutcomeError, FeedbackReceipt, FeedbackIntentKind } from '../lib/agent-feedback-api';

interface PendingFeedbackIntent {
  viewerId: string;
  targetId: string;
  kind: FeedbackIntentKind;
  operationId: string;
  viewId?: string;
}

/** Persist only reconciliation identity, never the correction or message body. */
export function useFeedbackIntent(viewerId: string | null, targetId: string | null, kind: FeedbackIntentKind, viewId?: string) {
  const key = viewerId && targetId ? `atom.feedback-intent.v1:${JSON.stringify([viewerId, kind, targetId, ...(viewId ? [viewId] : [])])}` : null;
  const scope = useRef(key);
  scope.current = key;
  const mounted = useRef(false);
  const lock = useRef<string | null>(null);
  const [state, setState] = useState<{ key: string | null; pending: PendingFeedbackIntent | null; busy: boolean; ready: boolean; notice: string }>({
    key: null, pending: null, busy: false, ready: false, notice: '',
  });
  const read = useCallback((): PendingFeedbackIntent | null => {
    if (!key) return null;
    const raw = sessionStorage.getItem(key);
    if (!raw) return null;
    const value = JSON.parse(raw);
    const prefix = `agent:${kind === 'agent' ? 'feedback' : 'canvas-feedback'}:`;
    if (value.viewerId !== viewerId || value.targetId !== targetId || value.kind !== kind || value.viewId !== viewId
        || typeof value.operationId !== 'string' || !value.operationId.startsWith(prefix)
        || !/^[A-Za-z0-9:_-]+$/.test(value.operationId)) {
      throw new Error('Invalid pending feedback identity');
    }
    return value;
  }, [key, viewerId, targetId, kind, viewId]);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => {
    lock.current = null;
    try {
      const pending = read();
      setState({ key, pending, busy: false, ready: !!key,
        notice: pending ? 'Confirmation is pending. Check the original feedback before submitting another correction.' : '' });
    } catch {
      setState({ key, pending: null, busy: false, ready: false,
        notice: 'Pending feedback could not be loaded. No new feedback was sent.' });
    }
  }, [key, read]);
  const run = useCallback(async (recover: boolean,
    perform: (operationId: string) => Promise<FeedbackReceipt>): Promise<FeedbackReceipt | null> => {
    if (!key || scope.current !== key || lock.current === key || !mounted.current) return null;
    lock.current = key;
    let pending: PendingFeedbackIntent | null = null;
    const update = (next: typeof state) => {
      if (mounted.current && scope.current === key) setState(next);
    };
    try {
      pending = read();
      if (!recover && pending) {
        update({ key, pending, busy: false, ready: true,
          notice: 'Confirmation is pending. Check the original feedback before submitting another correction.' });
        return null;
      }
      if (recover && !pending) return null;
      if (!pending) {
        const candidate = { viewerId: viewerId!, targetId: targetId!, kind, operationId: feedbackOperationId(kind), ...(viewId ? { viewId } : {}) };
        // Persistence must succeed BEFORE transport is called.
        sessionStorage.setItem(key, JSON.stringify(candidate));
        pending = candidate;
      }
      update({ key, pending, busy: true, ready: true, notice: '' });
      const result = await perform(pending.operationId);
      // A receipt discarded by a vanished/different view has not been
      // presented. Keep its identity for GET reconciliation on return.
      if (!mounted.current || scope.current !== key) return null;
      const stored = read();
      if (stored?.operationId === pending.operationId) sessionStorage.removeItem(key);
      update({ key, pending: null, busy: false, ready: true, notice: 'Feedback recorded.' });
      return mounted.current && scope.current === key ? result : null;
    } catch (error) {
      const none = error instanceof FeedbackOutcomeError && error.confirmedNoEffect;
      if (none && pending) {
        try { if (read()?.operationId === pending.operationId) sessionStorage.removeItem(key); } catch { /* keep blocked below */ }
      }
      update({ key, pending: none ? null : pending, busy: false, ready: !!pending,
        notice: none ? 'Feedback was refused; no change was made.'
          : pending ? 'Confirmation is unavailable. Check the original feedback; do not submit it again.'
            : 'The operation identity could not be saved. No feedback was sent.' });
      return null;
    } finally {
      if (lock.current === key) lock.current = null;
    }
  }, [key, viewerId, targetId, kind, viewId, read]);
  const current: typeof state = state.key === key ? state : { key, pending: null, busy: false, ready: false, notice: '' };
  return { ...current,
    hasPending: () => { try { return !!read(); } catch { return true; } },
    blocked: !current.ready || current.busy || !!current.pending,
    submit: (perform: (operationId: string) => Promise<FeedbackReceipt>) => run(false, perform),
    recover: (perform: (operationId: string) => Promise<FeedbackReceipt>) => run(true, perform),
  };
}
