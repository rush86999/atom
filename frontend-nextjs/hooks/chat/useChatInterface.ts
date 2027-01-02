'use client';

import { useState, useRef, useEffect, useCallback } from "react";
import { ChatMessageData, ReasoningStep, reasoningTextToStep, normalizeDocumentSources } from "@/components/GlobalChat/ChatMessage";
import { useToast } from "@/components/ui/use-toast";
import { useFileUpload } from "@/hooks/useFileUpload";
import { getCurrentUserId } from "@/lib/identity";
import { getOpenCanvasChatContext } from "@/hooks/useCanvasStateRegistration";
import { chatTurnTouchedCanvas, syncCanvasFromStore } from "@/lib/canvasSync";
import { useTurnStream } from "@/hooks/chat/useTurnStream";
import { explicitPartialOutcome } from "@/hooks/chat/partialOutcome";
import { resolveSession } from "@/hooks/chat/turnBinding";
import { isScheduleReviewRequest } from "@/components/chat/ScheduleReview";

type SessionCreatedMeta = {
    /** False when the session id is only being adopted/announced and there is
     * no newly persisted reply yet (e.g. a stream's first frame). The sidebar
     * refreshes only after the authoritative POST has persisted the reply. */
    refreshHistory?: boolean;
};

interface UseChatInterfaceProps {
    sessionId: string | null;
    initialAgentId?: string | null;
    /** Goal run this chat was opened from (?goal_run_id=…) — carried into
     * the request context so /teach scopes to the goal being worked. */
    initialGoalRunId?: string | null;
    onSessionCreated?: (sessionId: string, meta?: SessionCreatedMeta) => void;
}

const HEADER_PROMPT_TITLE_MAX_LENGTH = 60;

/** Short, whitespace-normalized title used in the chat header when the
 * session has no explicit custom title. */
const headerPromptTitle = (value: unknown): string => {
    if (typeof value !== "string") return "";
    const normalized = value.replace(/\s+/g, " ").trim();
    if (!normalized) return "";
    if (normalized.length <= HEADER_PROMPT_TITLE_MAX_LENGTH) return normalized;
    return `${normalized.slice(0, HEADER_PROMPT_TITLE_MAX_LENGTH - 3).trimEnd()}...`;
};

const currentUserIdSafe = (): string => {
    try {
        return getCurrentUserId() ?? "";
    } catch {
        return "";
    }
};

const titleOwnerKey = (sessionId: string | null, userId: string = currentUserIdSafe()): string =>
    `${userId}\u0000${resolveSession(sessionId) ?? ""}`;

/**
 * A chat message plus the turn-ownership fields streamed frames need in order
 * to reach the right reply.
 *
 * It EXTENDS ChatMessageData rather than replacing it, so
 * components/chat/MessageList.tsx and everything else that renders
 * `messages` keeps accepting the array unchanged — no component edit is needed
 * to make the main chat stream.
 */
type TurnBoundMessage = ChatMessageData & {
    /** The server's per-turn execution id. Frames are routed by this, so two
     * overlapping turns never share a bubble. */
    executionId?: string;
    /** True while tokens for this turn are still arriving. */
    streaming?: boolean;
    /** True while a streamed draft is visible but this panel's authoritative
     * HTTP POST has not settled yet. A draft is not a finished answer. */
    pending?: boolean;
    /** The agent that produced this turn, when the frame carried one. */
    agentId?: string;
    /** Exact identity of a persisted failure, so its synthetic POST bubble and
     * durable history row converge in either arrival order. */
    failureIdentity?: FailureIdentity;
    /** This panel's own optimistic user prompt (not yet confirmed by history). */
    localOptimistic?: boolean;
    /** Answer text confirmed by this panel's authoritative HTTP response. */
    authoritative?: boolean;
};

type FailureIdentity = {
    sessionId?: string;
    executionId?: string;
    errorType?: string;
};

const CHECKING_ANSWER_STATUS = "Checking answer...";
const DEFAULT_STATUS_MESSAGE = "Agent is thinking...";
/** Hard client deadline for one /api/chat/message turn. The abort timer, the
 * request timeout, and the timeout notice all share this single value. */
const CHAT_REQUEST_TIMEOUT_MS = 300000;

/** Stable, turn-unique bubble id. Keying on the EXECUTION (not the session)
 * is what lets two turns coexist: a session-keyed id is reused across turns,
 * so turn N's reply overwrites turn N-1's bubble. */
const streamBubbleId = (executionId: string) => `stream_${executionId}`;

/** Reserved provider-saturation frame (whitespace-normalized). It is a
 * retryable TERMINAL error, never a normal assistant answer and never a
 * provider setup/top-up problem. Keep in sync with the backend's
 * `_BUSY_STREAM_ERROR_TEXT`. */
const BUSY_STREAM_ERROR_TEXT =
    "[Error: All LLM providers are busy serving another request. Please retry in a moment.]";

const isBusyStreamErrorText = (content: unknown): boolean =>
    typeof content === "string"
    && content.replace(/\s+/g, " ").trim() === BUSY_STREAM_ERROR_TEXT;

/** A persisted response may carry the backend's own failure classification.
 * Failed turns reuse the existing error message type (and its badge) rather
 * than introducing a second visual vocabulary for history. */
const isFailedHistoryResponse = (response: any): boolean => {
    if (!response || typeof response !== "object") return false;
    if (response.success === false) return true;
    if (typeof response.failure_reason === "string" && response.failure_reason.trim()) return true;
    if (typeof response.outcome === "string") {
        const outcome = response.outcome.trim().toLowerCase();
        return outcome === "error"
            || outcome === "errored"
            || outcome === "timeout"
            || outcome === "aborted"
            || outcome === "cancelled"
            || outcome === "canceled"
            || outcome === "rejected"
            || outcome.startsWith("fail")
            || outcome.endsWith("_failed");
    }
    return false;
};

const optionalHistoryString = (value: unknown): string | undefined =>
    typeof value === "string" && value.trim() ? value : undefined;

/** A persisted schedule-review marker is trusted only when it is a string
 * that the same shared explicit-request predicate accepts (a parseable named
 * schedule or a conservative review-only instruction). Response prose alone
 * is never evidence of a review turn. */
const readScheduleReviewRequest = (value: unknown): string | undefined =>
    typeof value === "string" && isScheduleReviewRequest(value) ? value : undefined;

const SCHEDULE_REVIEW_MESSAGE_ID_RE =
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The optional review link key is trusted only as a UUID and only alongside
 * a valid schedule_review_request in the same metadata payload. */
const readScheduleReviewMessageId = (
    value: unknown,
    hasValidRequest: boolean,
): string | undefined =>
    hasValidRequest && typeof value === "string" && SCHEDULE_REVIEW_MESSAGE_ID_RE.test(value)
        ? value
        : undefined;

const responseFailureType = (response: any): string | undefined =>
    optionalHistoryString(response?.error_code)
    || optionalHistoryString(response?.failure_reason)
    || optionalHistoryString(response?.outcome);

const sameFailureIdentity = (a?: FailureIdentity, b?: FailureIdentity): boolean => {
    if (!a || !b || !a.sessionId || !b.sessionId || a.sessionId !== b.sessionId) return false;
    return !!a.executionId
        && a.executionId === b.executionId
        && !!a.errorType
        && a.errorType === b.errorType;
};

/** The legacy `streaming:*` stream, when the frame names one. The main chat's
 * own orchestrator does NOT emit these (it emits chat_token*), but
 * `core/agent_execution_service.py` and `core/atom_agent_endpoints.py` do, and
 * `MessageList` renders `streamingContent` by `currentStreamId`. Kept working
 * for those producers; never allowed to finish a turn it does not own. */
const legacyStreamId = (msg: any): string | null => {
    const id = msg?.id ?? msg?.data?.id;
    return typeof id === "string" && id ? id : null;
};

const resolvedAssistant = (messages: TurnBoundMessage[], execution: string) =>
    messages.find(m => m.type === "assistant" && m.executionId === execution
        && m.id !== streamBubbleId(execution));

const mergeSavedAssistant = (saved: TurnBoundMessage, live: TurnBoundMessage): TurnBoundMessage => {
    const scheduleReviewRequest = live.scheduleReviewRequest ?? saved.scheduleReviewRequest;
    const scheduleReviewMessageId = scheduleReviewRequest
        ? (live.scheduleReviewRequest === scheduleReviewRequest
            ? live.scheduleReviewMessageId
                ?? (saved.scheduleReviewRequest === scheduleReviewRequest
                    ? saved.scheduleReviewMessageId
                    : undefined)
            : saved.scheduleReviewMessageId)
        : undefined;
    return {
        ...saved,
        // The durable saved answer wins over a differing live/HTTP body so the
        // panel matches what a reload reads from history.
        ...(live.authoritative ? { authoritative: true } : {}),
        actions: saved.actions?.length ? saved.actions : live.actions,
        model: live.model ?? saved.model,
        provider: live.provider ?? saved.provider,
        memoryContext: live.memoryContext ?? saved.memoryContext,
        workbookResult: live.workbookResult ?? saved.workbookResult,
        reasoning: live.reasoning ?? saved.reasoning,
        teaching: live.teaching ?? saved.teaching,
        outcome: live.outcome ?? saved.outcome,
        documentSources: live.documentSources ?? saved.documentSources,
        reasoningTrace: live.reasoningTrace ?? saved.reasoningTrace,
        scheduleReviewRequest,
        ...(scheduleReviewMessageId ? { scheduleReviewMessageId } : {}),
    };
};

export const useChatInterface = ({ sessionId, initialAgentId, initialGoalRunId, onSessionCreated }: UseChatInterfaceProps) => {
    const [input, setInput] = useState("");
    // Pending user-submitted images (data URLs) for the next send — routed
    // to vision-capable models via the chat request images field.
    const [pendingImages, setPendingImages] = useState<string[]>([]);
    const [isProcessing, setIsProcessing] = useState(false);
    const [statusMessage, setStatusMessage] = useState(DEFAULT_STATUS_MESSAGE);
    // BACKGROUND-RUN INDICATOR (2026-09-29): a turn that forked a canvas
    // edit to the background ("still running in the background") binds a
    // pending chip to THIS run — spinner until the terminal
    // `chat_continuation` WS event, then honest still-running wording
    // after a stale window (never an eternal spinner, never fake
    // completion).
    const [backgroundRun, setBackgroundRun] = useState<{
        continuationId?: string;
        executionId?: string;
        since: number;
    } | null>(null);
    const [messages, setMessages] = useState<TurnBoundMessage[]>([]);
    const [pendingApproval, setPendingApproval] = useState<{ action_id: string; tool: string; reason: string } | null>(null);
    const [currentStreamId, setCurrentStreamId] = useState<string | null>(null);
    // Custom/fetched title is stored with the session+user it belongs to so a
    // previous conversation's title can never bleed into a newly selected one
    // (even before the session-switch effect runs).
    const [customTitle, setCustomTitle] = useState<{ ownerKey: string; title: string } | null>(null);
    // The hire this chat is scoped to (from ?agent_id=…). Surfaced in the UI
    // so the user can always see WHO they're talking to.
    const [chatAgent, setChatAgent] = useState<{ name: string; category: string | null; status: string | null } | null>(null);
    const [isEditingTitle, setIsEditingTitle] = useState(false);
    const [tempTitle, setTempTitle] = useState("");
    const messagesEndRef = useRef<HTMLDivElement>(null);
    // AbortController for cancelling the in-flight POST (handleStop).
    const abortControllerRef = useRef<AbortController | null>(null);
    // Safety-net timeout so isProcessing never gets permanently stuck if
    // streaming:complete is missed or the id mismatches.
    const processingTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    // Dedupe guard: set true when the REST path appends the assistant message,
    // so the WebSocket streaming:complete path doesn't append a duplicate.
    const _restFulfilledRef = useRef(false);
    // Reasoning steps that arrive over WS BEFORE this turn's bubble exists. The
    // old handler silently DROPPED them (steps only attach to a trailing
    // assistant message, and while the agent is generating the last message is
    // the user's) — so the "Reasoning Process" drawer never showed anything on
    // the main chat page.
    const _pendingStepsRef = useRef<ReasoningStep[]>([]);
    // Executions whose provisional streamed assistant was discarded by a
    // settled turn (authoritative failure, timeout, or user stop). A late
    // token/done/step frame for that execution must not re-create the bubble.
    const _discardedExecutionsRef = useRef<Set<string>>(new Set());
    // Legacy streaming:* ids that can no longer settle this panel: started or
    // completed while an authoritative POST was pending, or cut off by a
    // stop/timeout. Legacy ids are not chat_token execution ids.
    const _discardedLegacyStreamsRef = useRef<Set<string>>(new Set());
    const _legacyStreamIdRef = useRef<string | null>(null);
    // Monotonic per-panel sequence for local, non-execution-bound messages.
    // A fixed id (or Date.now() alone) repeats when the same refusal is
    // submitted twice, giving React duplicate message keys.
    const _localMessageSeqRef = useRef(0);
    // True from the start of this panel's own POST until the authoritative HTTP
    // result (or an abort/timeout) settles it. A websocket `chat_token_done`
    // ends the STREAM, not the turn: the draft stays pending and the composer
    // stays locked until persistence is confirmed.
    const _awaitingAuthoritativeRef = useRef(false);
    // Per-send generation so an old request's finally cannot unlock a newer turn.
    const _sendSeqRef = useRef(0);
    // Monotonic counter for genuine conversation switches. A regenerate
    // started in a previous conversation must not restore its exchange or
    // warn after the switch.
    const _sessionSwitchSeqRef = useRef(0);
    // Session id this panel itself announced (stream adoption or HTTP result).
    // Its echo back through the sessionId prop is adoption, not a session switch.
    const _announcedSessionRef = useRef<string | null>(null);
    // Last session/agent pair the mount/switch effect actually handled. Keeps
    // rerenders with an unstable callback identity from re-running the switch.
    const _sessionEffectKeyRef = useRef<{ sessionId: string | null; initialAgentId?: string | null } | null>(null);
    // Monotonic per-history-request guard so a late response from an old
    // session (or an older refresh) cannot overwrite the current transcript.
    const _historyRequestSeqRef = useRef(0);
    // Same guard for the title fetch, which has its own request lifetime.
    const _titleRequestSeqRef = useRef(0);
    const turnRef = useRef<{ localExecution: () => string | null } | null>(null);
    const sessionIdRef = useRef(sessionId);
    // Session/user whose transcript is currently in `messages`. A fallback
    // title is only derived when this matches the selected conversation.
    const [_messagesOwnerKey, setMessagesOwnerKey] = useState<string | null>(null);

    // Turn ownership (which execution this panel's POST is waiting on, which
    // session it is showing, how many frames it declined to bind) lives in
    // useTurnStream below — the shared mechanism every surface that POSTs to
    // /api/chat/message uses. See hooks/chat/turnBinding.ts for why the rules
    // are general rather than per-surface.

    const { toast } = useToast();
    const { uploadFile, isUploading } = useFileUpload();

    const [activeAttachments, setActiveAttachments] = useState<any[]>([]);
    const [isVoiceModeOpen, setIsVoiceModeOpen] = useState(false);
    // P1.1: structured LLM-provider error for actionable recovery.
    // Null when there is no provider error to show.
    const [providerError, setProviderError] = useState<{ message: string; recovery_url: string; error_code: string } | null>(null);

    const scrollToBottom = useCallback(() => {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }, []);

    // Remove a provisional draft that was never confirmed as a saved answer
    // (timeout or user stop). Only a bubble still marked pending is removed, so
    // stopping after an earlier turn was confirmed cannot delete that saved
    // answer. The execution is blacklisted so late frames cannot resurrect it.
    const discardUnconfirmedDraft = useCallback((execution: string | null) => {
        if (!execution) return;
        _discardedExecutionsRef.current.add(execution);
        const id = streamBubbleId(execution);
        setMessages(prev => prev.some(m => m.type === "assistant" && m.id === id && m.pending)
            ? prev.filter(m => !(m.type === "assistant" && m.id === id && m.pending))
            : prev);
    }, []);

    // Remove this turn's provisional streamed draft after an authoritative
    // failure, and refuse to let late frames re-create it.
    const discardPendingDraft = useCallback((execution: string | null) => {
        if (!execution) return;
        _discardedExecutionsRef.current.add(execution);
        const id = streamBubbleId(execution);
        setMessages(prev => prev.some(m => m.type === "assistant" && m.id === id)
            ? prev.filter(m => !(m.type === "assistant" && m.id === id))
            : prev);
    }, []);

    const announceSession = useCallback((sid: string, meta?: SessionCreatedMeta) => {
        const realSession = !!sid && sid !== "new" && sid !== "unknown";
        if (onSessionCreated && realSession) {
            _announcedSessionRef.current = sid;
        }
        if (meta && realSession) {
            onSessionCreated?.(sid, meta);
        } else {
            onSessionCreated?.(sid);
        }
    }, [onSessionCreated]);

    const loadSessionHistory = useCallback(async (sid: string, opts?: { silent?: boolean; selfAdoption?: boolean }) => {
        const requestSeq = ++_historyRequestSeqRef.current;
        const silent = opts?.silent === true;
        const isSelfAdoption = opts?.selfAdoption === true;
        const requestUserId = getCurrentUserId();
        const isCurrent = () => _historyRequestSeqRef.current === requestSeq
            && resolveSession(sessionIdRef.current) === resolveSession(sid)
            && getCurrentUserId() === requestUserId;
        try {
            if (!silent) {
                setIsProcessing(true);
                setStatusMessage("Loading history...");
            }
            const { apiClient } = await import('../../lib/api-client');
            let response: any;
            try {
                response = await apiClient.get(`/api/chat/history/${sid}?user_id=${requestUserId}`, {
                    timeout: 8000,
                    // @ts-ignore
                    retry: false
                });
            } catch (error: any) {
                if (!isCurrent()) return;
                // The backend tolerates most history failures (200 + empty)
                // so this catch only runs on transport/403/5xx.
                console.error("Failed to load history:", error);
                if (error?.response?.status === 403) {
                    // 403 = this session id belongs to another account (a stale id
                    // persisted in localStorage from an earlier login/test run).
                    // Drop the stale pointer and switch to a fresh session so the
                    // error doesn't recur on every load.
                    if (typeof window !== "undefined") {
                        window.localStorage.removeItem("atom_chat_session_id");
                    }
                    onSessionCreated?.("new");
                }
                toast({
                    title: "Could not load history",
                    description: "Failed to load conversation history. Starting fresh.",
                    variant: "warning",
                });
                return;
            }

            if (!isCurrent()) return;
            if (response && response.status === 200) {
                const data = response.data || {};
                if (data.messages && Array.isArray(data.messages)) {
                    const chatMessages: TurnBoundMessage[] = [];
                    // Executions whose durable USER prompt is present in history.
                    // Used to replace, not duplicate, this panel's optimistic prompt.
                    const savedPromptExecutions = new Set<string>();
                    // On self adoption the live transcript already holds this
                    // panel's turn(s). History can only be merged into it through
                    // a reliable identity (execution id); never by matching text.
                    // If any saved turn cannot be paired that way, skip the merge
                    // entirely and keep the live transcript, which already has no
                    // duplicates.
                    let pendingPrompt = false;
                    let skipSelfAdoptionMerge = false;

                    data.messages.forEach((historyItem: any, idx: number) => {
                        const responseObject = historyItem.response && typeof historyItem.response === 'object'
                            ? historyItem.response : {};
                        const failed = isFailedHistoryResponse(responseObject);
                        const errorCode = failed
                            ? responseFailureType(responseObject)
                            : undefined;
                        const partialOutcome = failed
                            ? undefined
                            : explicitPartialOutcome(responseObject.outcome);
                        const persistedModel = optionalHistoryString(responseObject.model);
                        const persistedProvider = optionalHistoryString(responseObject.provider);
                        const executionId = optionalHistoryString(historyItem.execution_id);
                        const failureIdentity: FailureIdentity | undefined = failed ? {
                            sessionId: sid,
                            executionId,
                            errorType: errorCode,
                        } : undefined;

                        const assistantContent = historyItem.response?.message || historyItem.response;
                        const hasAssistantContent = !!assistantContent && (
                            typeof assistantContent === 'string'
                            || (typeof assistantContent === 'object' && !!assistantContent.message)
                        );

                        if (isSelfAdoption && hasAssistantContent && !executionId) {
                            skipSelfAdoptionMerge = true;
                        }
                        if (isSelfAdoption && hasAssistantContent && executionId
                            && !pendingPrompt && !historyItem.message) {
                            // A saved answer without its own saved prompt would
                            // be prepended ahead of the live prompt it belongs to.
                            skipSelfAdoptionMerge = true;
                        }

                        // Prefer the durable backend message id (needed by
                        // fork-from-here); fall back to a positional id for
                        // legacy payloads that don't carry one.
                        if (historyItem.message) {
                            if (isSelfAdoption && pendingPrompt) {
                                skipSelfAdoptionMerge = true;
                            }
                            chatMessages.push({
                                id: historyItem.id || `msg_user_${idx}`,
                                type: "user",
                                content: historyItem.message,
                                timestamp: new Date(historyItem.timestamp || Date.now()),
                                actions: [],
                            });
                            if (executionId) savedPromptExecutions.add(executionId);
                            // A split user row is paired with the next row's
                            // reply; a combined legacy row already has one.
                            pendingPrompt = !hasAssistantContent;
                        }

                        if (hasAssistantContent) {
                            if (executionId && pendingPrompt) {
                                savedPromptExecutions.add(executionId);
                            }
                            pendingPrompt = false;
                        }

                        const assistantActions = historyItem.response?.suggested_actions || historyItem.response?.metadata?.actions || [];
                        // Guarded: only the saved turn's response.metadata may
                        // supply document links; malformed/missing data is
                        // dropped and legacy payloads stay field-for-field
                        // identical (no empty documentSources key).
                        const assistantDocumentSources = normalizeDocumentSources(
                            historyItem.response?.metadata?.document_sources,
                        );
                        const assistantScheduleReviewRequest = failed
                            ? undefined
                            : readScheduleReviewRequest(
                                responseObject.metadata?.schedule_review_request,
                            );
                        const assistantScheduleReviewMessageId = readScheduleReviewMessageId(
                            responseObject.metadata?.schedule_review_message_id,
                            !!assistantScheduleReviewRequest,
                        );

                        if (assistantContent && typeof assistantContent === 'string') {
                            const historyReasoningStep = reasoningTextToStep(historyItem.reasoning);
                            chatMessages.push({
                                id: historyItem.id || `msg_assistant_${idx}`,
                                type: failed ? "error" : "assistant",
                                content: assistantContent,
                                timestamp: new Date(historyItem.timestamp || Date.now()),
                                actions: assistantActions,
                                reasoning: historyItem.reasoning || undefined,
                                workbookResult: historyItem.workbook_result || undefined,
                                ...(errorCode ? { errorCode } : {}),
                                ...(failureIdentity ? { failureIdentity } : {}),
                                ...(partialOutcome ? { outcome: partialOutcome } : {}),
                                ...(executionId ? { executionId } : {}),
                                ...(persistedModel ? { model: persistedModel } : {}),
                                ...(persistedProvider ? { provider: persistedProvider } : {}),
                                ...(assistantDocumentSources.length ? { documentSources: assistantDocumentSources } : {}),
                                ...(assistantScheduleReviewRequest ? { scheduleReviewRequest: assistantScheduleReviewRequest } : {}),
                                ...(assistantScheduleReviewMessageId ? { scheduleReviewMessageId: assistantScheduleReviewMessageId } : {}),
                                ...(historyReasoningStep ? { reasoningTrace: [historyReasoningStep] } : {}),
                            });
                        } else if (assistantContent && typeof assistantContent === 'object' && assistantContent.message) {
                            const historyReasoningStep = reasoningTextToStep(historyItem.reasoning);
                            chatMessages.push({
                                id: historyItem.id || `msg_assistant_${idx}`,
                                type: failed ? "error" : "assistant",
                                content: assistantContent.message,
                                timestamp: new Date(historyItem.timestamp || Date.now()),
                                actions: assistantContent.suggested_actions || [],
                                reasoning: historyItem.reasoning || undefined,
                                ...(errorCode ? { errorCode } : {}),
                                ...(failureIdentity ? { failureIdentity } : {}),
                                ...(partialOutcome ? { outcome: partialOutcome } : {}),
                                ...(executionId ? { executionId } : {}),
                                ...(persistedModel ? { model: persistedModel } : {}),
                                ...(persistedProvider ? { provider: persistedProvider } : {}),
                                ...(assistantDocumentSources.length ? { documentSources: assistantDocumentSources } : {}),
                                ...(assistantScheduleReviewRequest ? { scheduleReviewRequest: assistantScheduleReviewRequest } : {}),
                                ...(assistantScheduleReviewMessageId ? { scheduleReviewMessageId: assistantScheduleReviewMessageId } : {}),
                                ...(historyReasoningStep ? { reasoningTrace: [historyReasoningStep] } : {}),
                            });
                        }
                    });
                    if (isSelfAdoption && pendingPrompt) {
                        skipSelfAdoptionMerge = true;
                    }

                    // A saved turn without a reliable identity cannot safely
                    // replace anything in the live transcript.
                    if (!(isSelfAdoption && skipSelfAdoptionMerge)) {
                        // MERGE, don't replace: history is fetched asynchronously —
                        // if the user already sent a message while it was loading,
                        // that optimistic message (ids are Date.now() strings,
                        // never `msg_*_${idx}`) must survive the history landing,
                        // otherwise sends during history load silently vanish.
                        const historyFailureIdentities = chatMessages
                            .map((m) => m.failureIdentity)
                            .filter((identity): identity is FailureIdentity => !!identity);
                        const historyReplyExecutions = new Set(chatMessages
                            .filter((m) => (m.type === "assistant" || m.type === "error") && m.executionId)
                            .map((m) => m.executionId));
                        const historyIds = new Set(chatMessages.map((m) => m.id));
                        setMessages((prev) => {
                            const localExecution = turnRef.current?.localExecution() ?? null;
                            if (isSelfAdoption) {
                                const savedExecutionIds = new Set([
                                    ...savedPromptExecutions,
                                    ...historyReplyExecutions,
                                ]);
                                if (savedExecutionIds.size > 0) {
                                    const attributable = prev.some((m) =>
                                        (m.type === "assistant" && !!m.executionId
                                            && savedExecutionIds.has(m.executionId))
                                        || (m.type === "error" && !!m.failureIdentity?.executionId
                                            && savedExecutionIds.has(m.failureIdentity.executionId)))
                                        || (!!localExecution && savedExecutionIds.has(localExecution));
                                    if (!attributable) return prev;
                                }
                            }
                            // A durable history row for a turn this panel also shows
                            // optimistically has two identities for its prompt (the
                            // durable id and this panel's local id). Keep the durable
                            // prompt and drop the optimistic duplicate, pairing by the
                            // reply execution (assistant or failure) rather than text.
                            const localPromptIdsToDrop = new Set<string>();
                            const dropPromptBefore = (index: number) => {
                                for (let j = index - 1; j >= 0; j -= 1) {
                                    const candidate = prev[j];
                                    if (candidate.type === "user") {
                                        if (candidate.localOptimistic) localPromptIdsToDrop.add(candidate.id);
                                        return;
                                    }
                                }
                            };
                            prev.forEach((m, index) => {
                                const execution = m.executionId
                                    || (m.type === "error" ? m.failureIdentity?.executionId : undefined);
                                if (!execution || !savedPromptExecutions.has(execution)) return;
                                dropPromptBefore(index);
                            });
                            if (localExecution && savedPromptExecutions.has(localExecution)
                                && !prev.some((m) => m.executionId === localExecution
                                    || m.failureIdentity?.executionId === localExecution)) {
                                dropPromptBefore(prev.length);
                            }
                            return [
                                ...chatMessages.map(saved => {
                                    if (saved.type !== "assistant" || !saved.executionId) return saved;
                                    const live = prev.find(m => m.type === "assistant"
                                            && m.executionId === saved.executionId && m.authoritative)
                                        ?? resolvedAssistant(prev, saved.executionId);
                                    return live ? mergeSavedAssistant(saved, live) : saved;
                                }),
                                ...prev.filter((m) => !historyIds.has(m.id)
                                    && !localPromptIdsToDrop.has(m.id)
                                    && !((m.type === "assistant" || m.type === "error")
                                        && !!m.executionId
                                        && historyReplyExecutions.has(m.executionId))
                                    && !(m.type === "error" && !!m.failureIdentity?.executionId
                                        && historyReplyExecutions.has(m.failureIdentity.executionId))
                                    && !historyFailureIdentities.some((identity) =>
                                        sameFailureIdentity(m.failureIdentity, identity))),
                            ];
                        });
                    }
                }
            }
        } catch (error: any) {
            if (!isCurrent()) return;
            console.error("Failed to load history:", error);
            if (error?.response?.status === 403) {
                // 403 = this session id belongs to another account (a stale id
                // persisted in localStorage from an earlier login/test run).
                // Drop the stale pointer and switch to a fresh session so the
                // error doesn't recur on every load.
                if (typeof window !== "undefined") {
                    window.localStorage.removeItem("atom_chat_session_id");
                }
                onSessionCreated?.("new");
            }
            toast({
                title: "Could not load history",
                description: "Failed to load conversation history. Starting fresh.",
                variant: "warning",
            });
        } finally {
            if (!silent && isCurrent() && !_awaitingAuthoritativeRef.current) {
                setIsProcessing(false);
            }
        }
    }, [onSessionCreated, toast]);

    const handleTitleSave = async () => {
        const targetSessionId = sessionId;
        if (!targetSessionId || !resolveSession(targetSessionId) || !tempTitle.trim()) {
            setIsEditingTitle(false);
            return;
        }
        const targetUserId = getCurrentUserId();
        const targetOwnerKey = titleOwnerKey(targetSessionId, targetUserId);
        const isTargetCurrent = () => resolveSession(sessionIdRef.current) === resolveSession(targetSessionId)
            && getCurrentUserId() === targetUserId;

        try {
            const { apiClient } = await import('../../lib/api-client');
            const response = await apiClient.patch(`/api/chat/sessions/${targetSessionId}`, {
                title: tempTitle,
                user_id: targetUserId,
            }) as any;
            if (!isTargetCurrent()) return;
            const data = response.data || response;
            if (data.success) {
                // A rename supersedes any earlier title fetch still in flight.
                _titleRequestSeqRef.current += 1;
                setCustomTitle({ ownerKey: targetOwnerKey, title: tempTitle });
                toast({ title: "Renamed", description: "Session renamed successfully." });
            } else {
                toast({ variant: "error", title: "Error", description: "Failed to rename session." });
            }
        } catch (error) {
            if (!isTargetCurrent()) return;
            console.error("Rename failed", error);
            toast({ variant: "error", title: "Error", description: "Failed to rename session." });
        } finally {
            if (isTargetCurrent()) setIsEditingTitle(false);
        }
    };

    const handleSend = async (
        overrideText?: string,
        images?: string[],
        options?: { allowScheduleReview?: boolean },
    ): Promise<boolean> => {
        // overrideText is used by handleRegenerate to re-send the original
        // prompt (input is empty at that point). Without it, regenerate would
        // silently delete the exchange and produce nothing.
        const currentInput = (overrideText ?? input).trim();
        if (!currentInput && !(images && images.length)) return false;
        // An image with no text still needs a message body for the model.
        const effectiveInput = currentInput || (images && images.length ? "What do you see in this image?" : "");

        const plainTextOnly = !(images && images.length)
            && pendingImages.length === 0
            && activeAttachments.length === 0;
        // Only the same explicit, unquoted plain-text request qualifies,
        // whether it names a parseable workflow schedule or is a conservative
        // review-only instruction without one. The backend persists the
        // non-executing review turn; the marker that renders the review card
        // rides back in response metadata.
        const scheduleReviewRequested = options?.allowScheduleReview !== false
            && plainTextOnly
            && isScheduleReviewRequest(currentInput);

        // Clear any prior provider-error banner before attempting another send.
        setProviderError(null);

        const userMsg: TurnBoundMessage = {
            id: Date.now().toString(),
            type: "user",
            content: effectiveInput,
            timestamp: new Date(),
            images,
            localOptimistic: true,
        } as any;

        const sendSeq = ++_sendSeqRef.current;
        _awaitingAuthoritativeRef.current = true;
        setMessages(prev => [...prev, userMsg]);
        setInput("");
        setPendingImages([]);
        setIsProcessing(true);
        setStatusMessage(DEFAULT_STATUS_MESSAGE);
        _restFulfilledRef.current = false;
        // This turn's steps belong to THIS turn's reply — drop any stragglers
        // buffered from a turn that never resolved.
        _pendingStepsRef.current = [];
        // New local turn: no execution is claimed yet. The first
        // session-matching chat_token that arrives while this POST is in flight
        // adopts the role, because the server mints the execution id before it
        // emits a token.
        turn.beginLocalTurn();

        try {
            const { apiClient } = await import('../../lib/api-client');
            // Create an AbortController so handleStop can cancel this request.
            abortControllerRef.current = new AbortController();
            // Transport idempotency key for THIS submitted turn: axios-level
            // network retries resend the identical body (same key → the
            // server replays instead of re-executing); a user-composed
            // retry is a new turn and mints a new key below.
            const requestId = (typeof crypto !== "undefined" && crypto.randomUUID
                ? crypto.randomUUID()
                : `req_${Date.now()}_${Math.random().toString(36).slice(2)}`);
            // Safety-net: reset isProcessing after the shared request deadline
            // if no response/stream-complete.
            if (processingTimeoutRef.current) clearTimeout(processingTimeoutRef.current);
            processingTimeoutRef.current = setTimeout(() => {
                if (_sendSeqRef.current !== sendSeq) return;
                processingTimeoutRef.current = null;
                // No authoritative result arrived in time. Invalidate this send
                // BEFORE unlocking so a later POST resolution/rejection is stale
                // and cannot converge, append, or settle over the next turn.
                _sendSeqRef.current += 1;
                _awaitingAuthoritativeRef.current = false;
                if (abortControllerRef.current) {
                    abortControllerRef.current.abort();
                    abortControllerRef.current = null;
                }
                const timedOutExecution = turn.localExecution();
                // The streamed text was only a provisional draft. Remove it
                // instead of leaving it looking like a saved final answer, and
                // blacklist its execution against late token/done frames.
                discardUnconfirmedDraft(timedOutExecution);
                _pendingStepsRef.current = [];
                const activeLegacyId = _legacyStreamIdRef.current;
                if (activeLegacyId) {
                    _discardedLegacyStreamsRef.current.add(activeLegacyId);
                    _legacyStreamIdRef.current = null;
                }
                setCurrentStreamId(null);
                setStatusMessage(prev => (
                    prev === CHECKING_ANSWER_STATUS ? DEFAULT_STATUS_MESSAGE : prev
                ));
                setIsProcessing(false);
                setMessages(prev => [...prev, {
                    id: `incomplete-timeout-${timedOutExecution || sendSeq}`,
                    type: "error",
                    content: `Response incomplete (timeout): this request timed out after ${CHAT_REQUEST_TIMEOUT_MS / 1000} seconds before the answer could be confirmed as saved. Check chat history before you retry.`,
                    timestamp: new Date(),
                }]);
            }, CHAT_REQUEST_TIMEOUT_MS);

            const response = await apiClient.post("/api/chat/message", {
                message: effectiveInput,
                images: images && images.length ? images.slice(0, 2) : undefined,
                session_id: sessionId,
                user_id: getCurrentUserId(),
                request_id: requestId,
                context: {
                    current_page: "/chat",
                    agent_id: initialAgentId,
                    // Opened from a goal run: carry it so a /teach in this chat
                    // scopes the lesson to the goal the agent is working
                    // (deterministic — no inference needed).
                    ...(initialGoalRunId ? { goal_run_id: initialGoalRunId } : {}),
                    // An open canvas (any canvas app that registers into the
                    // window.atom.canvas registry) rides along so the chat
                    // can co-edit it — same contract the /canvas/{id} panel
                    // sends. The backend plans against the durable audit
                    // trail, so this is an identifier + best-effort snapshot.
                    ...(getOpenCanvasChatContext() || {}),
                    ...(scheduleReviewRequested ? { schedule_review: true } : {}),
                    conversation_history: messages.slice(-5).map(m => ({
                        role: m.type === "user" ? "user" : "assistant",
                        content: m.content
                    })),
                    attachments: activeAttachments
                }
            }, {
                signal: abortControllerRef.current.signal,
                // Local 8B assessment turns (selection + grounded review +
                // guards) can exceed a short client bound. The backend's
                // ATOM_CHAT_TURN_BUDGET_SECONDS remains the hard stop; give the
                // served boundary room to receive the validated result.
                timeout: CHAT_REQUEST_TIMEOUT_MS,
                // @ts-ignore
                retry: false
            }) as any;

            // The user stopped (or a newer turn superseded this one) while the
            // POST was in flight: its late body must not append or converge.
            if (_sendSeqRef.current !== sendSeq) return false;
            setActiveAttachments([]);
            const data = response.data;

            // Model busy: provider saturation is RETRYABLE. Render it as a
            // terminal error bubble — never as a provider setup/top-up
            // prompt, and never trigger an automatic paid retry. The reserved
            // busy frame may already have streamed into an assistant bubble;
            // drop that residue so the error is the turn's result.
            if (data && (data.error_code === "model_busy"
                || data.failure_reason === "model_busy"
                || isBusyStreamErrorText(data.message))) {
                if (processingTimeoutRef.current) {
                    clearTimeout(processingTimeoutRef.current);
                    processingTimeoutRef.current = null;
                }
                if (data.session_id && data.session_id !== "unknown") {
                    announceSession(data.session_id);
                }
                const busyExecutionId = data.execution_id;
                // Prefer the execution this panel actually bound its stream to;
                // an HTTP echo of a different id must not delete another turn's
                // draft.
                const boundExecutionId = turn.localExecution();
                const discardedBusyExecutionId = boundExecutionId || busyExecutionId || null;
                if (discardedBusyExecutionId) {
                    _discardedExecutionsRef.current.add(discardedBusyExecutionId);
                }
                const busyMessageId =
                    `model-busy-${busyExecutionId || Date.now()}`;
                const streamedBusyMessageId =
                    `model-busy-${discardedBusyExecutionId || Date.now()}`;
                const httpExecutionId = optionalHistoryString(busyExecutionId);
                const failureIdentity: FailureIdentity = {
                    sessionId: (() => {
                        const responseSessionId = optionalHistoryString(data.session_id);
                        return responseSessionId && responseSessionId !== "unknown"
                            ? responseSessionId
                            : optionalHistoryString(sessionId);
                    })(),
                    executionId: boundExecutionId && httpExecutionId
                        && boundExecutionId !== httpExecutionId
                        ? undefined
                        : httpExecutionId || boundExecutionId || undefined,
                    errorType: responseFailureType(data) || "model_busy",
                };
                const busyFailureMessage: TurnBoundMessage = {
                    id: busyMessageId,
                    type: "error",
                    content: isBusyStreamErrorText(data.message)
                        ? BUSY_STREAM_ERROR_TEXT
                        : (data.message || BUSY_STREAM_ERROR_TEXT),
                    errorCode: "model_busy",
                    timestamp: new Date(),
                    failureIdentity,
                };
                setMessages(prev => {
                    const messagesWithoutBusy = prev.filter(m => !(
                        (m.type === "assistant"
                         && !!discardedBusyExecutionId
                         && m.id === streamBubbleId(discardedBusyExecutionId))
                        || (m.type === "error"
                         && (m.id === busyMessageId || m.id === streamedBusyMessageId))
                    ));
                    if (messagesWithoutBusy.some(m => m.id === busyMessageId
                            || sameFailureIdentity(m.failureIdentity, failureIdentity))) {
                        return messagesWithoutBusy;
                    }
                    return [...messagesWithoutBusy, busyFailureMessage];
                });
                return false;
            }

            // P1.1: detect actionable structured provider/model failures and
            // surface them as a recovery banner rather than an opaque error
            // toast. Both codes persist a session before failing.
            if (data && (data.error_code === "no_llm_provider" || data.error_code === "no_suitable_configured_model")) {
                const noSuitableModel = data.error_code === "no_suitable_configured_model";
                const fallbackCopy = noSuitableModel
                    ? "No enabled model can handle chat replies. Choose a chat-capable model in AI settings."
                    : "No AI provider configured.";
                setProviderError({
                    message: data.message || (noSuitableModel
                        ? fallbackCopy
                        : "You need an AI provider to do this."),
                    recovery_url: noSuitableModel ? "/settings/ai" : (data.recovery_url || "/settings/ai"),
                    error_code: data.error_code,
                });
                // The backend still created/persisted a session for this turn
                // (the user message is stored before the LLM call is attempted),
                // so propagate the real session id — otherwise a reload loses
                // the conversation entirely.
                if (data.session_id && data.session_id !== "unknown") {
                    announceSession(data.session_id);
                }
                const refusalPrefix = noSuitableModel
                    ? "no-suitable-configured-model"
                    : "no-provider";
                const refusalId = `${refusalPrefix}-${++_localMessageSeqRef.current}`;
                discardPendingDraft(turn.localExecution());
                setMessages(prev => [...prev, {
                    id: refusalId,
                    type: "system",
                    content: data.message || fallbackCopy,
                    timestamp: new Date(),
                }]);
                return false;
            }

            // Budget-exceeded: surface as a distinct error-type message so the
            // UI renders a budget-halted alert (not a normal assistant bubble).
            // Mirrors the no_llm_provider structured-error pattern above.
            if (data && data.error_code === "budget_exceeded") {
                if (processingTimeoutRef.current) {
                    clearTimeout(processingTimeoutRef.current);
                    processingTimeoutRef.current = null;
                }
                if (data.session_id && data.session_id !== "unknown") {
                    announceSession(data.session_id);
                }
                discardPendingDraft(turn.localExecution());
                setMessages(prev => [...prev, {
                    id: "budget-exceeded",
                    type: "error",
                    content: data.message || "Budget limit reached — execution halted.",
                    timestamp: new Date(),
                }]);
                return false;
            }

            // Turn-budget exhausted: the backend bounded this turn's reply
            // generation and answered with a structured failure instead of
            // letting the request run past the shared client timeout. Render
            // it as a retryable error bubble — do NOT fall through to the
            // success path, which would show an empty reply.
            if (data && data.error_code === "turn_budget_exceeded") {
                if (processingTimeoutRef.current) {
                    clearTimeout(processingTimeoutRef.current);
                    processingTimeoutRef.current = null;
                }
                if (data.session_id && data.session_id !== "unknown") {
                    announceSession(data.session_id);
                }
                discardPendingDraft(turn.localExecution());
                setMessages(prev => [...prev, {
                    id: `turn-budget-${Date.now()}`,
                    type: "error",
                    content: data.message
                        || "This turn ran past its time budget before a reply could be generated. Please try again.",
                    timestamp: new Date(),
                }]);
                return false;
            }

            // SHARED STRUCTURED-FAILURE HANDLING (2026-10-08 owner
            // priority 3): ANY backend response with success=false and a
            // message reaches the user as the backend's own truthful
            // text — never the generic data.error branch below, which
            // replaced messages like the empty-stream reply ("the model
            // returned no content…") with an opaque "Failed to process
            // request". Preserves the failure classification
            // (error_code), adopts the returned conversation identity so
            // a reload keeps the turn, keeps the composer usable (this
            // branch returns without touching sending state), and keys
            // the bubble by request/message identity instead of a fixed
            // "error" id (fixed ids collide across turns and break
            // convergence with persisted history).
            if (data && data.success === false && data.message) {
                if (processingTimeoutRef.current) {
                    clearTimeout(processingTimeoutRef.current);
                    processingTimeoutRef.current = null;
                }
                if (data.session_id && data.session_id !== "unknown") {
                    announceSession(data.session_id);
                }
                // The draft on screen is keyed by the execution this panel's own
                // POST bound to. The response may omit that id or echo a
                // different one; when both exist they are NOT interchangeable,
                // and trusting the HTTP id could delete another turn's draft.
                // Use the bound id, falling back to the HTTP id only when no
                // stream frame was ever bound (so no bound bubble exists).
                const boundExecutionId = turn.localExecution();
                const httpExecutionId = optionalHistoryString(data.execution_id);
                const discardedExecutionId = boundExecutionId || httpExecutionId || null;
                if (discardedExecutionId) {
                    _discardedExecutionsRef.current.add(discardedExecutionId);
                }
                const failureIdentity: FailureIdentity = {
                    sessionId: (() => {
                        const responseSessionId = optionalHistoryString(data.session_id);
                        return responseSessionId && responseSessionId !== "unknown"
                            ? responseSessionId
                            : optionalHistoryString(sessionId);
                    })(),
                    executionId: boundExecutionId && httpExecutionId
                        && boundExecutionId !== httpExecutionId
                        ? undefined
                        : httpExecutionId || boundExecutionId || undefined,
                    errorType: responseFailureType(data),
                };
                const failureId = `failure-${data.error_code || "unknown"}-${
                    discardedExecutionId || Date.now()}`;
                const failureMessage: TurnBoundMessage = {
                    id: failureId,
                    type: "error",
                    content: data.message,
                    errorCode: data.error_code || undefined,
                    timestamp: new Date(),
                    failureIdentity,
                };
                setMessages(prev => {
                    const messagesWithoutDraft = prev.filter(m =>
                        !discardedExecutionId || m.type !== "assistant"
                        || m.id !== streamBubbleId(discardedExecutionId),
                    );
                    if (messagesWithoutDraft.some(m => m.id === failureId
                            || sameFailureIdentity(m.failureIdentity, failureIdentity))) {
                        return messagesWithoutDraft;
                    }
                    return [...messagesWithoutDraft, failureMessage];
                });
                return false;
            }

            // Clear the safety-net timeout on any successful resolution.
            if (processingTimeoutRef.current) {
                clearTimeout(processingTimeoutRef.current);
                processingTimeoutRef.current = null;
            }

            if (data.success && data.message) {
                // A forked background run: bind the pending indicator to
                // this run's ids (resolved by the chat_continuation
                // handler below).
                const _bgCanvasEdit = (data as any)?.data?.canvas_edit
                    || (data as any)?.metadata?.canvas_edit;
                if (_bgCanvasEdit?.background_started) {
                    setBackgroundRun({
                        continuationId: _bgCanvasEdit.continuation_id || undefined,
                        executionId: _bgCanvasEdit.execution_id || undefined,
                        since: Date.now(),
                    });
                }

                // Attach this turn's buffered WS steps, and fall back to the
                // REST payload's chain-of-thought when no WS step carried it
                // (stale socket / history-only clients still get the drawer).
                const bufferedSteps = _pendingStepsRef.current;
                _pendingStepsRef.current = [];
                const restReasoningStep = reasoningTextToStep(data.reasoning);
                const reasoningTrace: ReasoningStep[] = [
                    ...bufferedSteps,
                    ...(restReasoningStep && !bufferedSteps.some(
                        s => (s.thought || "").trim() === (data.reasoning || "").trim()
                    ) ? [restReasoningStep] : []),
                ];
                // Immediate HTTP responses carry the same optional source list
                // under metadata.document_sources; validate before it can reach
                // the link disclosure. Zero valid items => no field (legacy
                // rendering unchanged).
                const documentSources = normalizeDocumentSources(
                    data.metadata?.document_sources,
                );
                const scheduleReviewRequest = options?.allowScheduleReview !== false
                    ? readScheduleReviewRequest(data.metadata?.schedule_review_request)
                    : undefined;
                const scheduleReviewMessageId = readScheduleReviewMessageId(
                    data.metadata?.schedule_review_message_id,
                    !!scheduleReviewRequest,
                );
                const partialOutcome = explicitPartialOutcome(data.outcome);
                const executionId = optionalHistoryString(data.execution_id);
                const agentMsg: TurnBoundMessage = {
                    id: (Date.now() + 1).toString(),
                    type: "assistant",
                    content: data.message,
                    timestamp: new Date(),
                    authoritative: true,
                    actions: data.metadata?.actions || data.suggested_actions || [],
                    model: data.model,
                    provider: data.provider,
                    memoryContext: data.memory_context || undefined,
                    workbookResult: (data as any)?.data?.workbook_result
                        || (data as any)?.metadata?.workbook_result
                        || undefined,
                    reasoning: data.reasoning || undefined,
                    ...(partialOutcome ? { outcome: partialOutcome } : {}),
                    ...(executionId ? { executionId } : {}),
                    ...(documentSources.length ? { documentSources } : {}),
                    ...(scheduleReviewRequest ? { scheduleReviewRequest } : {}),
                    ...(scheduleReviewMessageId ? { scheduleReviewMessageId } : {}),
                    // Train-from-chat: the backend attaches `teaching` to the
                    // turn (a /teach confirmation, or a detected directive
                    // awaiting one-click confirmation). Rendered inline by
                    // ChatMessage so both chat surfaces stay identical.
                    ...(data.metadata?.teaching
                        ? { teaching: data.metadata.teaching }
                        : {}),
                    ...(reasoningTrace.length ? { reasoningTrace } : {}),
                };
                // CONVERGE WITH THE STREAM. If this turn already streamed a
                // bubble, the HTTP response is the authoritative FINAL text for
                // that same bubble — replace it in place (keeping its id, its
                // position under the right question, its execution binding and
                // any reasoning the stream already attached). Appending here is
                // what produced two bubbles with the same answer.
                // Run inside the functional update so a token/done update still
                // queued in the same React batch is seen: a stale snapshot would
                // miss the pending draft and append a duplicate beside it.
                setMessages(prev => {
                    // A session-history request can already contain the saved
                    // reply even while this POST is settling. Its assistant
                    // row carries the same execution and the durable ID.
                    const savedExecutionId = executionId || turn.localExecution() || undefined;
                    const saved = savedExecutionId ? resolvedAssistant(prev, savedExecutionId) : undefined;
                    if (saved && savedExecutionId) {
                        const confirmed = mergeSavedAssistant(saved, agentMsg);
                        return prev.filter(m => m.type !== "assistant"
                            || m.id !== streamBubbleId(savedExecutionId))
                            .map(m => m === saved ? confirmed : m);
                    }
                    return turn.converge(prev, {
                        content: data.message,
                        ...(executionId ? { executionId } : {}),
                        actions: agentMsg.actions,
                        model: agentMsg.model,
                        provider: agentMsg.provider,
                        memoryContext: agentMsg.memoryContext,
                        reasoning: agentMsg.reasoning,
                        ...(agentMsg.teaching ? { teaching: agentMsg.teaching } : {}),
                        ...(agentMsg.outcome ? { outcome: agentMsg.outcome } : {}),
                        ...(agentMsg.documentSources ? { documentSources: agentMsg.documentSources } : {}),
                        ...(scheduleReviewRequest ? { scheduleReviewRequest } : {}),
                        ...(scheduleReviewMessageId ? { scheduleReviewMessageId } : {}),
                        ...(reasoningTrace.length ? { reasoningTrace } : {}),
                        // The HTTP response is the authoritative result: the
                        // streamed draft is no longer pending.
                        pending: false,
                        authoritative: true,
                    }) ?? [...prev, agentMsg];
                });
                // Mark this generation as REST-fulfilled so the WebSocket
                // streaming:complete path doesn't append a duplicate.
                _restFulfilledRef.current = true;
                // This turn is now durable. Tell the parent even when the
                // session already existed (empty/auto-created sessions keep
                // the same id), so the history sidebar can refresh its
                // title/count once — never from streaming tokens or drafts.
                const durableSessionId = optionalHistoryString(data.session_id);
                if (durableSessionId
                    && durableSessionId !== sessionId
                    && durableSessionId !== "new"
                    && durableSessionId !== "unknown") {
                    announceSession(durableSessionId);
                } else {
                    const currentSessionId = optionalHistoryString(sessionId);
                    if (currentSessionId
                        && currentSessionId !== "new"
                        && currentSessionId !== "unknown") {
                        onSessionCreated?.(currentSessionId);
                    }
                }
                // The agent just co-edited (or acted on) the open canvas. The
                // WS canvas:update broadcast is the primary live carrier, but
                // a stale socket can silently drop it — re-broadcast the
                // audit-trail content locally so every mounted canvas host
                // converges (lib/canvasSync; the /canvas/{id} page does the
                // same via its own refetch).
                if (chatTurnTouchedCanvas(data)) {
                    void syncCanvasFromStore(
                        data.metadata?.canvas_edit?.canvas_id
                        || data.metadata?.canvas_action?.canvas_id
                        || undefined,
                    );
                }
                return true;
            } else {
                throw new Error(data.error || "Failed to process request");
            }
        } catch (error) {
            if (_sendSeqRef.current !== sendSeq) return false;
            // A transport/parse failure is not a persisted answer either: drop
            // this turn's provisional draft and keep late frames from reviving it.
            const failedExecutionId = turn.localExecution();
            if (failedExecutionId) {
                _discardedExecutionsRef.current.add(failedExecutionId);
            }
            console.error("Chat error:", error);
            setMessages(prev => [
                ...prev.filter(m => !(
                    m.type === "assistant"
                    && !!failedExecutionId
                    && m.id === streamBubbleId(failedExecutionId)
                )),
                {
                    id: "error",
                    type: "system",
                    content: "⚠️ I encountered an error. Please check your connection and try again.",
                    timestamp: new Date(),
                },
            ]);
            return false;
        } finally {
            // Clear the safety-net timeout on EVERY exit path, not just
            // success. Without this, an error/early-return (no_llm_provider,
            // budget_exceeded, network failure) left the 30s timer armed, so
            // it later fired setIsProcessing(false) during an unrelated future
            // interaction (BUG-014).
            // Only the turn still owning the composer may settle it: an aborted
            // or superseded POST must not unlock a newer turn.
            if (_sendSeqRef.current === sendSeq) {
                if (processingTimeoutRef.current) {
                    clearTimeout(processingTimeoutRef.current);
                    processingTimeoutRef.current = null;
                }
                _awaitingAuthoritativeRef.current = false;
                setStatusMessage(prev => (
                    prev === CHECKING_ANSWER_STATUS ? DEFAULT_STATUS_MESSAGE : prev
                ));
                setIsProcessing(false);
            }
        }
    };

    const handleFeedback = async (messageId: string, type: 'thumbs_up' | 'thumbs_down', comment?: string) => {
        try {
            const { apiClient } = await import('../../lib/api-client');
            // Look up the message so feedback carries which model produced it —
            // this closes the loop for learning-based routing.
            const ratedMessage = messages.find(m => m.id === messageId);
            const response = await apiClient.post("/api/chat/feedback", {
                message_id: messageId,
                feedback: type,
                comment: comment,
                model: ratedMessage?.model,
                provider: ratedMessage?.provider,
                // The thinking that produced the rated reply — training signal
                // (backend also falls back to persisted message metadata).
                reasoning: ratedMessage?.reasoning
                    || (ratedMessage?.reasoningTrace || [])
                        .map(s => s.thought || "").filter(Boolean).join("\n\n")
                    || undefined,
            });

            const data = (response as any).data || response;

            if (data.success || response.status === 200) {
                toast({
                    title: "Feedback Submitted",
                    description: "Thank you for your feedback!",
                });
            } else {
                throw new Error(data.error || "Failed to submit feedback");
            }
        } catch (error) {
            console.error("Feedback error:", error);
            toast({
                title: "Error",
                description: "Failed to submit feedback. Please try again.",
                variant: "error"
            });
        }
    };

    const handleRegenerate = async (messageId: string) => {
        // Find the assistant message being regenerated and the user message
        // that preceded it, so we can re-send the original prompt.
        const idx = messages.findIndex(m => m.id === messageId);
        if (idx < 0) return;
        // Walk back to the previous user message.
        let userIdx = idx - 1;
        while (userIdx >= 0 && messages[userIdx].type !== 'user') userIdx -= 1;
        if (userIdx < 0) return;
        const originalPrompt = messages[userIdx].content;
        const switchSeq = _sessionSwitchSeqRef.current;

        // Record an implicit negative signal for the response being regenerated
        // (the user asked for a different answer = the previous one wasn't good).
        try {
            const { apiClient } = await import('../../lib/api-client');
            const ratedMessage = messages[idx];
            await apiClient.post("/api/chat/feedback", {
                message_id: messageId,
                feedback: "thumbs_down",
                comment: "regenerated",
                model: ratedMessage?.model,
                provider: ratedMessage?.provider,
            });
        } catch {
            // Non-fatal — the regenerate still proceeds.
        }
        // A genuine switch during the feedback call means this exchange is no
        // longer on screen; do not mutate or re-send into the new conversation.
        if (_sessionSwitchSeqRef.current !== switchSeq) return;

        // Remove everything from the user message onward (the old exchange)
        // and re-send the original prompt to get a fresh response. Save the
        // original messages so we can restore them if the regenerate fails.
        const originalMessages = [...messages];
        setMessages(prev => prev.slice(0, userIdx));
        // handleSend never throws (it swallows errors internally), so the
        // boolean return is the failure signal: restore the original exchange
        // so the user doesn't lose their conversation.
        const ok = await handleSend(originalPrompt, undefined, { allowScheduleReview: false });
        if (!ok) {
            // The switch also aborted the POST: its failure belongs to the old
            // conversation, so never restore stale messages or warn here.
            if (_sessionSwitchSeqRef.current !== switchSeq) return;
            setMessages(originalMessages);
            toast({
                title: "Regenerate failed",
                description: "Could not generate a new response. Your original exchange is preserved.",
                variant: "error",
            });
        }
    };

    const handleStop = async () => {
        // Abort the in-flight POST so the backend connection is dropped and
        // a late response doesn't append after the "stopped" message.
        if (abortControllerRef.current) {
            abortControllerRef.current.abort();
            abortControllerRef.current = null;
        }
        if (processingTimeoutRef.current) {
            clearTimeout(processingTimeoutRef.current);
            processingTimeoutRef.current = null;
        }
        // Stopping is itself the settlement: a late frame from the aborted turn
        // must not mutate its draft, leave the composer pending or re-lock it.
        _sendSeqRef.current += 1;
        _awaitingAuthoritativeRef.current = false;
        const stoppedExecution = turn.localExecution();
        // The stop notice below is the only terminal outcome. A draft streamed
        // before the stop was never confirmed as saved, so remove it rather
        // than leaving it looking like a completed answer, and reject its late
        // frames. Confirmed earlier turns are untouched.
        discardUnconfirmedDraft(stoppedExecution);
        _pendingStepsRef.current = [];
        const activeLegacyId = _legacyStreamIdRef.current;
        if (activeLegacyId) {
            _discardedLegacyStreamsRef.current.add(activeLegacyId);
            _legacyStreamIdRef.current = null;
        }
        setCurrentStreamId(null);
        setStatusMessage(prev => (
            prev === CHECKING_ANSWER_STATUS ? DEFAULT_STATUS_MESSAGE : prev
        ));
        // Best-effort: tell the backend to cancel the in-flight processing
        // so it stops consuming tokens / executing tools. Non-blocking — the
        // frontend proceeds regardless.
        if (sessionId) {
            import('../../lib/api-client').then(({ apiClient }) => {
                apiClient.post(`/api/chat/cancel/${sessionId}`).catch(() => {});
            });
        }
        setIsProcessing(false);
        const stopMsg: ChatMessageData = {
            id: Date.now().toString(),
            type: "system",
            content: "🚫 Agent execution stopped by user.",
            timestamp: new Date(),
        };
        setMessages(prev => [...prev, stopMsg]);
    };

    // Resolve the hire this chat is scoped to (?agent_id=…) for the identity
    // bar — independent of the welcome effect so restored sessions show it too.
    useEffect(() => {
        if (!initialAgentId) {
            setChatAgent(null);
            return;
        }
        let cancelled = false;
        import('../../lib/api-client').then(({ apiClient }) => {
            apiClient.get(`/api/agents/${initialAgentId}`, {
                timeout: 5000,
                // @ts-ignore
                retry: false
            })
                .then((resp: any) => {
                    if (cancelled) return;
                    const a = resp?.data?.data ?? resp?.data;
                    const name = a?.display_name || a?.name;
                    if (!name) return;
                    setChatAgent({ name, category: a?.category ?? null, status: a?.status ?? null });
                })
                .catch(() => { /* identity bar stays hidden */ });
        });
        return () => { cancelled = true; };
    }, [initialAgentId]);

    useEffect(() => {
        const last = _sessionEffectKeyRef.current;
        if (last && last.sessionId === sessionId && last.initialAgentId === initialAgentId) {
            return;
        }
        _sessionEffectKeyRef.current = { sessionId, initialAgentId };
        sessionIdRef.current = sessionId;
        _historyRequestSeqRef.current += 1;
        const titleRequestSeq = ++_titleRequestSeqRef.current;
        const realSession = resolveSession(sessionId);
        const announcedSession = _announcedSessionRef.current;
        _announcedSessionRef.current = null;

        const fetchTitle = (sid: string) => {
            const requestUserId = getCurrentUserId();
            const ownerKey = titleOwnerKey(sid, requestUserId);
            const isCurrentTitle = () => _titleRequestSeqRef.current === titleRequestSeq
                && resolveSession(sessionIdRef.current) === resolveSession(sid)
                && getCurrentUserId() === requestUserId;
            import('../../lib/api-client').then(({ apiClient }) => {
                if (!isCurrentTitle()) return;
                apiClient.get(`/api/chat/sessions/${sid}?user_id=${requestUserId}`, {
                    timeout: 5000,
                    // @ts-ignore
                    retry: false
                })
                    .then((resp: any) => {
                        if (!isCurrentTitle()) return;
                        const data = resp.data || resp;
                        const isDefaultTitle = data?.title_is_default === true;
                        const explicitTitle = !isDefaultTitle
                            && typeof data?.title === "string"
                            && data.title.trim()
                            ? data.title
                            : null;
                        if (explicitTitle) {
                            setCustomTitle({ ownerKey, title: explicitTitle });
                        } else {
                            // No custom title: fall back to the first user
                            // prompt of THIS conversation (derived below).
                            setCustomTitle(prev => (prev && prev.ownerKey === ownerKey ? null : prev));
                        }
                    }).catch((e: any) => console.log("Bg fetch title error", e));
            });
        };

        if (realSession && announcedSession === realSession) {
            // The sessionId prop is the echo of the session THIS panel just
            // created/adopted for its own turn. Keep the optimistic prompt,
            // streamed draft and processing lock; refresh history silently so
            // its merge converges with (never clears) that turn.
            setMessagesOwnerKey(titleOwnerKey(realSession));
            loadSessionHistory(realSession, { silent: true, selfAdoption: true });
            fetchTitle(realSession);
            return;
        }

        // Genuine session switch (or initial mount): an in-flight turn from the
        // previous conversation must not append to the newly selected one.
        _sessionSwitchSeqRef.current += 1;
        _sendSeqRef.current += 1;
        _awaitingAuthoritativeRef.current = false;
        if (processingTimeoutRef.current) {
            clearTimeout(processingTimeoutRef.current);
            processingTimeoutRef.current = null;
        }
        if (abortControllerRef.current) {
            abortControllerRef.current.abort();
            abortControllerRef.current = null;
        }
        _pendingStepsRef.current = [];

        if (realSession) {
            // BUG-106: Clear messages immediately so the previous session's
            // conversation doesn't flash during the async history fetch.
            setMessagesOwnerKey(titleOwnerKey(realSession));
            setMessages([]);
            setIsProcessing(false);
            // A background run bound to the OLD session must not leak into
            // this one.
            setBackgroundRun(null);
            loadSessionHistory(realSession);
            fetchTitle(realSession);
        } else {
            setMessagesOwnerKey(titleOwnerKey(null));
            setIsProcessing(false);
            setBackgroundRun(null);
            setMessages([
                {
                    id: "welcome",
                    type: "assistant",
                    content: "Hello! I'm your Atom Assistant. How can I help you today?",
                    timestamp: new Date(),
                }
            ]);
        }
    }, [sessionId, initialAgentId, loadSessionHistory]);

    // Chatting WITH a hire: greet as that employee, not the generic platform
    // assistant. Kept in its own effect so StrictMode's mount → cleanup →
    // replay cancels the first fetch and still issues the second, without
    // bypassing the session-switch guard above.
    useEffect(() => {
        if (resolveSession(sessionId) || !initialAgentId) return;
        let cancelled = false;
        import('../../lib/api-client').then(({ apiClient }) => {
            apiClient.get(`/api/agents/${initialAgentId}`, {
                timeout: 5000,
                // @ts-ignore
                retry: false
            })
                .then((resp: any) => {
                    if (cancelled) return;
                    const a = resp?.data?.data ?? resp?.data;
                    const name = a?.display_name || a?.name;
                    if (!name) return;
                    const role = a?.category ? `${a.category} ` : "";
                    setMessages([
                        {
                            id: "welcome",
                            type: "assistant",
                            content: `Hello! I'm ${name}, your ${role}hire. How can I help you today?`,
                            timestamp: new Date(),
                        }
                    ]);
                })
                .catch(() => { /* keep generic welcome */ });
        });
        return () => { cancelled = true; };
    }, [sessionId, initialAgentId]);

    const loadSessionHistoryRef = useRef<((sid: string) => Promise<void>) | null>(null);
    const toastRef = useRef(toast);
    const _pendingStepsRef2 = _pendingStepsRef;
    useEffect(() => {
        loadSessionHistoryRef.current = loadSessionHistory;
        toastRef.current = toast;
        sessionIdRef.current = sessionId;
    });

    // THE SHARED TURN STREAM. Lossless intake (one `onMessage` registration,
    // every frame observed, inputs mirrored into refs so no frame is handled by
    // a stale render) plus the general binding rules from ./turnBinding.
    const turn = useTurnStream<TurnBoundMessage>({
        sessionId,
        isBusy: isProcessing,
        onSessionAdopted: (sid) => { announceSession(sid, { refreshHistory: false }); },
        onContinuation: (msg) => {
            // A background turn continuation landed (an edit finished after the
            // interactive turn ended): refresh history so the late assistant
            // message and updated canvas state appear, and tell the user.
            if (msg.session_id !== sessionIdRef.current) return;
            // Resolve the pending background-run indicator (by id when the
            // reply carried one; the terminal event is session-scoped).
            setBackgroundRun(null);
            const summary: string = msg.summary || "A background task finished.";
            const status: string = msg.status || "";
            const titles: Record<string, string> = {
                applied: "Background update finished",
                awaiting_approval: "Draft ready for your review",
                already_applied: "Update had already landed",
                conflict: "Canvas changed — update held back",
                cancelled: "Background update cancelled",
                failed: "Background update could not finish",
            };
            const good = status === "applied" || status === "already_applied";
            toastRef.current({
                title: titles[status] || "Background update finished",
                description: summary.slice(0, 160),
                variant: good ? "default" : "warning",
            });
            void loadSessionHistoryRef.current?.(msg.session_id);
        },
        onLocalTurnSettled: () => {
            // A `chat_token_done` frame ends the websocket STREAM, not the turn:
            // the HTTP POST is what persists the answer and unlocks the composer.
            // Keep the turn locked and surface the existing processing status
            // until the authoritative result (or abort/timeout) settles it.
            if (_awaitingAuthoritativeRef.current) {
                setStatusMessage(CHECKING_ANSWER_STATUS);
                return;
            }
            if (processingTimeoutRef.current) {
                clearTimeout(processingTimeoutRef.current);
                processingTimeoutRef.current = null;
            }
            setStatusMessage(prev => (
                prev === CHECKING_ANSWER_STATUS ? DEFAULT_STATUS_MESSAGE : prev
            ));
            setIsProcessing(false);
        },
        renderStream: (action) => {
            // The authoritative failure already discarded this turn's draft;
            // a frame flushed after it must not resurrect the bubble.
            if (_discardedExecutionsRef.current.has(action.execution)) return;
            // A draft that streamed for THIS panel's still-unconfirmed turn is
            // not a finished answer until the HTTP POST converges on it. Capture
            // that at frame arrival: a Stop/timeout in the same batch clears the
            // ref before the queued React updater runs.
            const pendingWhenArrived = _awaitingAuthoritativeRef.current
                && turn.localExecution() === action.execution;
            const markLocalPending = (next: TurnBoundMessage[]) => {
                if (!pendingWhenArrived) return next;
                const id = streamBubbleId(action.execution);
                return next.map(m => (m.id === id ? { ...m, pending: true } : m));
            };
            const applyFrameUnlessDiscarded = (
                apply: (prev: TurnBoundMessage[]) => TurnBoundMessage[],
            ) => (prev: TurnBoundMessage[]) => {
                if (_discardedExecutionsRef.current.has(action.execution)
                    || resolvedAssistant(prev, action.execution)) return prev;
                return markLocalPending(apply(prev));
            };
            if (action.kind === "token") {
                setMessages(applyFrameUnlessDiscarded(prev =>
                    turn.applyTokenFrame(prev, action.execution, action.delta, action.agentId)));
                return;
            }
            // The reserved busy frame is a retryable terminal error, not an
            // assistant answer. Surface it as such even before the POST
            // resolves; the POST carries the authoritative error code.
            if (isBusyStreamErrorText(action.content)) {
                const busyExecutionId = action.execution;
                const busyMessageId =
                    `model-busy-${busyExecutionId || Date.now()}`;
                const failureIdentity: FailureIdentity = {
                    sessionId: optionalHistoryString(sessionId),
                    executionId: optionalHistoryString(busyExecutionId),
                    errorType: "model_busy",
                };
                setMessages(prev => {
                    if (_discardedExecutionsRef.current.has(action.execution)) return prev;
                    const messagesWithoutBusy = prev.filter(m => !(
                        (m.type === "assistant"
                         && !!busyExecutionId
                         && m.id === streamBubbleId(busyExecutionId))
                        || (m.type === "error" && m.id === busyMessageId)
                    ));
                    if (messagesWithoutBusy.some(m => sameFailureIdentity(m.failureIdentity, failureIdentity))) {
                        return messagesWithoutBusy;
                    }
                    return [
                        ...messagesWithoutBusy,
                        {
                            id: busyMessageId,
                            type: "error",
                            content: BUSY_STREAM_ERROR_TEXT,
                            errorCode: "model_busy",
                            timestamp: new Date(),
                            failureIdentity,
                        },
                    ];
                });
                return;
            }
            setMessages(applyFrameUnlessDiscarded(prev =>
                turn.applyDoneFrame(prev, action.execution, action.content)));
        },
        onReasoningStep: (rawStep, execution, agentId) => {
            // A late step must not open a fresh assistant bubble for a turn the
            // failure response already settled and removed.
            if (execution && _discardedExecutionsRef.current.has(execution)) return;
            const step: ReasoningStep = {
                step: rawStep.step || 1,
                thought: rawStep.thought,
                action: rawStep.action,
                observation: rawStep.observation ?? rawStep.output,
                final_answer: rawStep.final_answer,
            };
            if (rawStep.action) {
                setStatusMessage(`Executing ${rawStep.action.tool ?? rawStep.action}...`);
            } else if (rawStep.thought) {
                setStatusMessage("Thinking...");
            }
            if (!execution) {
                // The step named no turn, so there is nowhere unambiguous to
                // put it. Buffer it for this panel's own HTTP reply, which is
                // the one place it can be placed without guessing.
                _pendingStepsRef2.current = [..._pendingStepsRef2.current, step];
                return;
            }
            setMessages(prev => {
                const saved = resolvedAssistant(prev, execution);
                if (saved) {
                    return prev.map(m => m === saved
                        ? { ...m, reasoningTrace: [...(m.reasoningTrace || []), step] }
                        : m);
                }
                return turn.applyStepFrame(prev, execution, step, agentId);
            });
        },
        onHitl: (phase, msg) => {
            if (phase === "paused") {
                setPendingApproval({ action_id: msg.action_id, tool: msg.tool, reason: msg.reason });
                setStatusMessage("Waiting for approval...");
                return;
            }
            setPendingApproval(null);
            setStatusMessage("Resuming execution...");
        },
        onLegacyStreamStart: (id) => {
            // While the authoritative POST is pending, a legacy stream cannot
            // own this turn's answer. Ignore it and remember its id so a
            // matching completion cannot append or unlock after the POST.
            if (_awaitingAuthoritativeRef.current || _discardedLegacyStreamsRef.current.has(id)) {
                _discardedLegacyStreamsRef.current.add(id);
                return;
            }
            _legacyStreamIdRef.current = id;
            setCurrentStreamId(id);
        },
        onLegacyStreamDone: (id, content) => {
            const legacyId = typeof id === "string" && id ? id : null;
            // A completion that arrived while the POST is pending (or belongs
            // to a legacy stream already cut off by stop/timeout) is not a
            // terminal settlement: never append it, clear the safety timer, or
            // unlock a turn the authoritative result has not settled yet.
            if (_awaitingAuthoritativeRef.current
                || (legacyId !== null && _discardedLegacyStreamsRef.current.has(legacyId))) {
                if (legacyId) _discardedLegacyStreamsRef.current.add(legacyId);
                if (!legacyId || _legacyStreamIdRef.current === legacyId) {
                    _legacyStreamIdRef.current = null;
                    setCurrentStreamId(null);
                }
                if (_awaitingAuthoritativeRef.current) {
                    setStatusMessage(CHECKING_ANSWER_STATUS);
                }
                return;
            }
            // Only ever called for the stream THIS panel started in legacy-only
            // mode (the shared layer drops foreign and unidentifiable
            // completions), so it is safe to resolve the turn here.
            if (!_restFulfilledRef.current) {
                const wsBuffered = _pendingStepsRef.current;
                _pendingStepsRef.current = [];
                setMessages(prev => [...prev, {
                    id,
                    type: "assistant" as const,
                    content,
                    timestamp: new Date(),
                    actions: [],
                    ...(wsBuffered.length ? { reasoningTrace: wsBuffered } : {}),
                }]);
            }
            _legacyStreamIdRef.current = null;
            setCurrentStreamId(null);
            setIsProcessing(false);
            if (processingTimeoutRef.current) {
                clearTimeout(processingTimeoutRef.current);
                processingTimeoutRef.current = null;
            }
        },
    });

    turnRef.current = turn;
    // The socket this surface uses is the one useTurnStream opened. Taking it
    // from there is what keeps /chat at one socket per panel.
    const { isConnected, streamingContent, subscribe } = turn.socket;

    useEffect(() => {
        scrollToBottom();
    }, [messages, statusMessage, streamingContent, scrollToBottom]);

    useEffect(() => {
        if (isConnected) {
            subscribe("workspace:default");
        }
    }, [isConnected, subscribe]);

    // Header title: explicit custom title first; otherwise a short normalized
    // first USER prompt from THIS conversation only. Synthetic welcome rows,
    // other conversations' messages, and stale responses never qualify.
    const currentTitleOwnerKey = titleOwnerKey(sessionId, currentUserIdSafe());
    const activeCustomTitle = customTitle && customTitle.ownerKey === currentTitleOwnerKey
        ? customTitle.title
        : "";
    const ownedMessages = _messagesOwnerKey === currentTitleOwnerKey ? messages : [];
    const firstUserPrompt = ownedMessages.find(m => m.type === "user" && m.id !== "welcome");
    const fallbackTitle = headerPromptTitle(firstUserPrompt?.content);
    const sessionTitle = activeCustomTitle
        || fallbackTitle
        || (resolveSession(sessionId) ? "Current Session" : "New Chat");

    return {
        input,
        setInput,
        pendingImages,
        setPendingImages,
        isProcessing,
        statusMessage,
        backgroundRun,
        messages,
        pendingApproval,
        sessionTitle,
        chatAgent,
        isEditingTitle,
        setIsEditingTitle,
        tempTitle,
        setTempTitle,
        messagesEndRef,
        isVoiceModeOpen,
        setIsVoiceModeOpen,
        activeAttachments,
        setActiveAttachments,
        isUploading,
        streamingContent,
        currentStreamId,
        handleSend,
        handleStop,
        handleTitleSave,
        handleFeedback,
        handleRegenerate,
        uploadFile,
        toast,
        providerError,
        clearProviderError: () => setProviderError(null)
    };
};
