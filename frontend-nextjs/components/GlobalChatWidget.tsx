import React, { useState, useEffect, useRef } from 'react';
import { authFetch } from "@/lib/auth-headers";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { MessageSquare, X, Minimize2, Maximize2, Trash2, AlertCircle } from "lucide-react";
import { ChatInput } from "./GlobalChat/ChatInput";
import { ChatMessage, ChatMessageData, ChatAction, ReasoningStep, reasoningTextToStep, normalizeDocumentSources } from "./GlobalChat/ChatMessage";
import { useToast } from "@/components/ui/use-toast";
import { cn } from "@/lib/utils";
import { useTurnStream } from "@/hooks/chat/useTurnStream";
import { explicitPartialOutcome } from "@/hooks/chat/partialOutcome";
import type { TurnBound } from "@/hooks/chat/turnBinding";
import { Badge } from "@/components/ui/badge";

import { useRouter } from 'next/router';
import { getCurrentUserId } from "@/lib/identity";
import { getOpenCanvasChatContext } from "@/hooks/useCanvasStateRegistration";
import { chatTurnTouchedCanvas, syncCanvasFromStore } from "@/lib/canvasSync";
import { authHeaders } from "@/lib/auth-headers";
import { fetchWithRetry } from "@/lib/retry";
import { useActionProposals } from "@/hooks/useActionProposals";
import { useUserRole } from "@/lib/user-role";
import AgentJobWaitPanel from "@/components/Agents/AgentJobWaitPanel";
import { loadLastAgentJob, rememberAgentJob, forgetAgentJobIfCurrent, type AgentJobRef } from "@/lib/agent-job-ref";

interface GlobalChatWidgetProps {
    userId?: string;
}

/**
 * The widget's transcript entries, extended with the turn-ownership fields a
 * streamed frame needs in order to reach the right reply. It EXTENDS
 * ChatMessageData so `components/GlobalChat/ChatMessage.tsx` and every existing
 * render path accept it unchanged.
 */
type WidgetMessage = ChatMessageData & TurnBound;

function buildWelcomeMessage(): ChatMessageData {
    return {
        id: "welcome",
        type: "assistant",
        content: 'Hi! I am your Universal ATOM Assistant. 🚀\n\nI can help you with:\n📅 **Calendar**: "Schedule meeting tomorrow"\n📧 **Email**: "Send email to boss"\n⚙️ **Workflows**: "Run Daily Report"\n\nWhat would you like to do?',
        timestamp: new Date(),
    };
}

/** A persisted response may carry the backend's own failure classification.
 * Failed turns reuse the existing error message type (and its badge) rather
 * than introducing a second visual vocabulary for history. */
function isFailedHistoryResponse(response: any): boolean {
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
}

function optionalHistoryString(value: unknown): string | undefined {
    return typeof value === "string" && value.trim() ? value : undefined;
}

export function GlobalChatWidget({ userId = "anonymous" }: GlobalChatWidgetProps) {
    const [isOpen, setIsOpen] = useState(false);
    const [messages, setMessages] = useState<WidgetMessage[]>([]);
    const [isLoading, setIsLoading] = useState(false);
    const [sessionId, setSessionId] = useState<string>("");
    // History hydration is best-effort over a network that restarts under
    // the page (backend restarts 15–20s). When it ultimately fails the user
    // must see THAT, not a welcome-only transcript that looks like an empty
    // account (2026-09-10: canvas chat looked wiped after a restart).
    const [historyError, setHistoryError] = useState(false);
    const [pendingApproval, setPendingApproval] = useState<{ action_id: string; tool: string; reason: string; task_job?: { agent_id: string; job_id: string; execution_id: string } } | null>(null);
    const [reviewJob, setReviewJob] = useState<(AgentJobRef & { principalId: string }) | null>(null);
    const [decisionSubmitting, setDecisionSubmitting] = useState(false);
    const [jobReadRevision, setJobReadRevision] = useState(0);
    const [unconfirmedDecision, setUnconfirmedDecision] = useState<string | null>(null);
    const decisionInFlightRef = useRef(false);
    const messagesEndRef = useRef<HTMLDivElement>(null);
    // WS reasoning steps that arrive before this turn's assistant message
    // exists (see the agent_step_update handler).
    const _pendingStepsRef = useRef<ReasoningStep[]>([]);
    // Synchronous view of the transcript. A `setMessages` updater body runs
    // LATER, when React processes the update, so the HTTP-convergence branch
    // below — which has already been decided by then — reads it from here.
    const messagesRef = useRef<WidgetMessage[]>([]);
    useEffect(() => { messagesRef.current = messages; }, [messages]);
    const { toast } = useToast();
    const router = useRouter();
    // The pending-approvals queue is TEAM_LEAD+ on the backend. Members were
    // polling it on every page and collecting a 403 (console noise, and the
    // widget treated "unknown" as an error). Only supervisors fetch it.
    const { isSupervisor, loading: roleLoading, userId: principalId } = useUserRole();
    const actionProposalsQuery = useActionProposals({
        statusFilter: "pending_approval",
        limit: 10,
    });
    const pendingProposalCount = actionProposalsQuery.pendingCount;
    const pendingProposals = pendingProposalCount !== null && pendingProposalCount > 0
        ? {
            count: pendingProposalCount,
            latest: actionProposalsQuery.pendingProposals?.[0]?.title ?? "",
        }
        : null;

    // Persist only opaque locators, keyed by the current server-read user.
    // AgentJobWaitPanel rechecks owner/scope against durable state on every GET.
    useEffect(() => {
        const ref = principalId ? loadLastAgentJob(principalId) : null;
        setReviewJob(ref && principalId ? { ...ref, principalId } : null);
    }, [principalId]);

    // Initialize session
    useEffect(() => {
        const welcomeMessage = buildWelcomeMessage();

        const storedSessionId = localStorage.getItem('atom_chat_session_id');

        if (storedSessionId) {
            setSessionId(storedSessionId);
            loadSessionHistory(storedSessionId, welcomeMessage);
        } else {
            const newSessionId = `session_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;
            setSessionId(newSessionId);
            localStorage.setItem('atom_chat_session_id', newSessionId);
            setMessages([welcomeMessage]);
        }
    }, []);

    // Scroll to bottom
    useEffect(() => {
        if (isOpen) {
            messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
        }
    }, [messages, isOpen, reviewJob]);

    // Fetch existing pending approvals proactively (mount) and again whenever
    // the popover opens. The original bug was a cross-origin call to the
    // backend's direct port — the same-origin Next.js proxy fixes that, so
    // fetching on mount is cheap again. Keeping it on mount preserves Atom's
    // governance-first approval-gate UX: an agent blocked mid-run is visible
    // without the user having to open chat first.
    useEffect(() => {
        const controller = new AbortController();

        if (roleLoading || !isSupervisor) {
            setPendingApproval(null);
            return () => controller.abort();
        }

        const fetchPendingApprovals = async () => {
            try {
                const res = await authFetch("/api/agents/approvals/pending", {
                    headers: authHeaders(),
                    signal: controller.signal,
                });

                if (!res.ok) {
                    // Never surface to the user — but "never log" is a different
                    // requirement. Auth failures get their own diagnostic: an
                    // expired token means UNKNOWN approvals, not an empty queue.
                    if (res.status === 401 || res.status === 403) {
                        console.warn(
                            `[ChatWidget] Pending approvals unauthorized (HTTP ${res.status}) — token may be missing/expired; queue treated as unknown.`
                        );
                    } else {
                        console.warn(`[ChatWidget] Pending approvals fetch failed (HTTP ${res.status}).`);
                    }
                    setPendingApproval(null);
                    return;
                }
                const data = await res.json().catch((): null => null);
                if (Array.isArray(data) && data.length > 0) {
                    const first = data[0];
                    setPendingApproval({
                        action_id: first.id,
                        tool: first.action_type,
                        reason: first.reason,
                        task_job: first.task_job,
                    });
                } else {
                    setPendingApproval(null);
                }
            } catch (err: any) {
                if (err?.name === 'AbortError') return;
                console.warn('[ChatWidget] Pending approvals unreachable:', err);
                setPendingApproval(null);
            }
        };
        fetchPendingApprovals();
        return () => controller.abort();
    }, [isOpen, isSupervisor, roleLoading]);

    useEffect(() => {
        if (isOpen) {
            void actionProposalsQuery.refetch();
        }
    }, [isOpen, actionProposalsQuery.refetch]);

    /**
     * Streamed-turn handling, shared with /chat and /canvas.
     *
     * This widget POSTs to the same `/api/chat/message` as every other chat
     * surface, so the orchestrator broadcasts this turn's reply here too — and
     * this socket is auto-subscribed to the `user:{id}` channel that carries
     * it. Before this, the widget read the single-slot `lastMessage` state and
     * handled only `agent_step_update`, so it received every token of every
     * reply (including other tabs' turns) and rendered none of them: the reply
     * appeared only when the POST resolved. It also appended a turn's first
     * reasoning step to whatever assistant message happened to be last, which
     * is the previous turn's answer.
     *
     * See hooks/chat/turnBinding.ts for the binding rules and why they are
     * general rather than per-surface.
     */
    const turn = useTurnStream<WidgetMessage>({
        sessionId: sessionId || null,
        isBusy: isLoading,
        onSessionAdopted: (sid) => {
            setSessionId(sid);
            localStorage.setItem('atom_chat_session_id', sid);
        },
        onLocalTurnSettled: () => { setIsLoading(false); },
        renderStream: (action) => {
            if (action.kind === "token") {
                setMessages(prev => turn.applyTokenFrame(prev, action.execution, action.delta, action.agentId));
                return;
            }
            setMessages(prev => turn.applyDoneFrame(prev, action.execution, action.content));
        },
        onReasoningStep: (rawStep, execution, agentId) => {
            const step: ReasoningStep = {
                step: rawStep.step || 1,
                thought: rawStep.thought,
                action: rawStep.action,
                observation: rawStep.observation ?? rawStep.output,
                final_answer: rawStep.final_answer,
            };
            if (!execution) {
                // The step named no turn, so there is nowhere unambiguous to
                // put it. Buffer it for this widget's own HTTP reply, which is
                // the one place it can be placed without guessing.
                _pendingStepsRef.current = [..._pendingStepsRef.current, step];
                return;
            }
            setMessages(prev => turn.applyStepFrame(prev, execution, step, agentId));
        },
        onHitl: (phase, msg) => {
            if (phase === "paused") {
                setPendingApproval({
                    action_id: msg.action_id,
                    tool: msg.tool,
                    reason: msg.reason,
                });
                toast({
                    title: "Approval Required",
                    description: `Action '${msg.tool}' needs your approval.`,
                    variant: "default",
                });
                return;
            }
            setPendingApproval(null);
        },
    });

    const { isConnected, subscribe } = turn.socket;

    // WebSocket subscription
    useEffect(() => {
        if (isConnected) {
            subscribe("workspace:default");
        }
    }, [isConnected, subscribe]);

    // --- history hydration plumbing -------------------------------------
    // Reconnect-triggered reload: the websocket auto-reconnects (unlimited
    // attempts in useWebSocket) when the backend restarts — but REST state
    // fetched before the restart stays stale/failed. A socket false→true
    // transition AFTER the initial mount connect is the signal that the
    // backend bounced: re-pull the transcript so the user's history
    // reappears without a manual page reload (2026-09-10: a restart left
    // the widget on a welcome-only transcript that looked wiped).
    const sessionIdRef = useRef(sessionId);
    useEffect(() => { sessionIdRef.current = sessionId; }, [sessionId]);
    const wsPrevConnectedRef = useRef<boolean | null>(null); // null = unobserved
    const reloadInFlightRef = useRef(false);
    // A reconnect that lands WHILE a hydration is already running (the
    // restart happened mid-fetch) queues exactly one follow-up instead of
    // being dropped on the floor by the in-flight guard.
    const reconnectPendingRef = useRef(false);

    const loadSessionHistory = async (sid: string, welcomeMsg: ChatMessageData) => {
        reloadInFlightRef.current = true;
        try {
            setIsLoading(true);
            // fetchWithRetry bridges transient blips (authFetch alone has no
            // retry); a full backend restart outlives it and is covered by
            // the reconnect-triggered reload below.
            const res = await fetchWithRetry(
                () => authFetch(`/api/chat/history/${sid}?user_id=${userId || getCurrentUserId()}`, {
                    headers: authHeaders(),
                })
            ).catch((): null => null);

            if (res && res.ok) {
                const data = await res.json().catch((): null => null);
                if (data && data.messages) {
                    const chatMessages: ChatMessageData[] = [];
                    const historyItems = Array.isArray(data.messages) ? data.messages : [];

                    historyItems.forEach((msg: any, idx: number) => {
                        if (!msg || typeof msg !== "object") return;
                        const timestamp = new Date(msg.timestamp || Date.now());
                        const flattenedContent = optionalHistoryString(msg.content);
                        const hasStructuredTurn = (msg.response !== undefined && msg.response !== null)
                            || typeof msg.message === 'string';

                        const pushFlattened = () => {
                            if (!flattenedContent) return;
                            const historyReasoningStep = msg.role === 'assistant'
                                ? reasoningTextToStep(msg.reasoning) : null;
                            const partialOutcome = msg.role === 'assistant' && !isFailedHistoryResponse(msg)
                                ? explicitPartialOutcome(msg.outcome)
                                : undefined;
                            chatMessages.push({
                                id: msg.id || `msg_${idx}`,
                                type: msg.role === 'user' ? 'user' : 'assistant',
                                content: flattenedContent,
                                timestamp,
                                actions: [] as ChatAction[],
                                reasoning: msg.reasoning || undefined,
                                ...(partialOutcome ? { outcome: partialOutcome } : {}),
                                ...(historyReasoningStep ? { reasoningTrace: [historyReasoningStep] } : {}),
                            });
                        };

                        // Flattened widget fixtures (role + content) remain a
                        // supported historical shape. A row that also carries
                        // canonical turn fields is parsed as the signed shape
                        // below so its nested assistant reply is never lost.
                        if (flattenedContent && !hasStructuredTurn) {
                            pushFlattened();
                            return;
                        }

                        // Canonical signed audit row: `message` is the user's
                        // text and `response` holds the assistant turn (a string
                        // in legacy payloads, an object in signed rows).
                        const response = msg.response;
                        const responseObject = response && typeof response === 'object' ? response : {};
                        const userContent = optionalHistoryString(msg.message);
                        const assistantContent = typeof response === 'string'
                            ? optionalHistoryString(response)
                            : optionalHistoryString(responseObject.message);

                        if (!userContent && !assistantContent) {
                            pushFlattened();
                            return;
                        }

                        if (userContent) {
                            chatMessages.push({
                                id: msg.id || `msg_user_${idx}`,
                                type: 'user',
                                content: userContent,
                                timestamp,
                                actions: [] as ChatAction[],
                            });
                        }

                        if (assistantContent) {
                            const failed = isFailedHistoryResponse(responseObject);
                            const partialOutcome = failed
                                ? undefined
                                : explicitPartialOutcome(responseObject.outcome);
                            const historyReasoningStep = reasoningTextToStep(msg.reasoning);
                            const assistantActions = Array.isArray(responseObject.suggested_actions)
                                ? responseObject.suggested_actions
                                : (Array.isArray(responseObject.metadata?.actions)
                                    ? responseObject.metadata.actions
                                    : []);
                            const assistantDocumentSources = normalizeDocumentSources(
                                responseObject.metadata?.document_sources,
                            );
                            const model = optionalHistoryString(responseObject.model);
                            const provider = optionalHistoryString(responseObject.provider);
                            const errorCode = failed
                                ? (optionalHistoryString(responseObject.failure_reason)
                                    || optionalHistoryString(responseObject.outcome))
                                : undefined;
                            const executionId = optionalHistoryString(msg.execution_id);

                            chatMessages.push({
                                id: msg.id || `msg_assistant_${idx}`,
                                type: failed ? 'error' : 'assistant',
                                content: assistantContent,
                                timestamp,
                                actions: assistantActions,
                                reasoning: msg.reasoning || undefined,
                                ...(errorCode ? { errorCode } : {}),
                                ...(partialOutcome ? { outcome: partialOutcome } : {}),
                                ...(executionId ? { executionId } : {}),
                                ...(model ? { model } : {}),
                                ...(provider ? { provider } : {}),
                                ...(assistantDocumentSources.length
                                    ? { documentSources: assistantDocumentSources } : {}),
                                ...(historyReasoningStep ? { reasoningTrace: [historyReasoningStep] } : {}),
                            });
                        }
                    });

                    if (chatMessages.length > 0) {
                        setMessages(chatMessages);
                        setHistoryError(false);
                        return;
                    }
                }
            } else if (res && res.status === 403) {
                // Stale session id owned by another account — drop it and
                // switch to a fresh session so subsequent sends don't keep
                // reusing the rejected id (removing only localStorage left
                // sessionId state pointing at the dead id until reload).
                localStorage.removeItem('atom_chat_session_id');
                const freshSessionId = `session_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;
                setSessionId(freshSessionId);
                localStorage.setItem('atom_chat_session_id', freshSessionId);
            }
            // Failure is NOT the same as empty. `res === null` is a thrown
            // network error; a non-ok Response is a restart answering
            // 502/503/504 rather than dropping the connection (the likeliest
            // mode behind a proxy). Before this, only the former was
            // surfaced, so a 503 still rendered a silent welcome-only
            // transcript — the exact symptom this fix exists to remove.
            // Only the 403 stale-session drop above is a legitimate
            // "start fresh".
            setMessages([welcomeMsg]);
            setHistoryError(res === null || (res.status !== 403 && !res.ok));
        } catch {
            setMessages([welcomeMsg]);
            setHistoryError(true);
        } finally {
            setIsLoading(false);
            reloadInFlightRef.current = false;
            if (reconnectPendingRef.current) {
                reconnectPendingRef.current = false;
                const pendingSid = sessionIdRef.current;
                if (pendingSid) void loadSessionHistory(pendingSid, buildWelcomeMessage());
            }
        }
    };

    useEffect(() => {
        const prev = wsPrevConnectedRef.current;
        wsPrevConnectedRef.current = isConnected;
        // Fire ONLY on a genuine false→true transition. Effect re-runs from
        // unrelated dependency changes with isConnected still true are
        // no-ops (prev === isConnected).
        if (prev === null || prev === isConnected || !isConnected) return;
        if (!sessionIdRef.current) return;
        if (reloadInFlightRef.current) {
            // The restart landed mid-hydration — queue one follow-up so the
            // reconnect is not swallowed by the in-flight load.
            reconnectPendingRef.current = true;
            return;
        }
        void loadSessionHistory(sessionIdRef.current, buildWelcomeMessage());
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [isConnected]);

    const handleSendMessage = async (text: string) => {
        const userMessage: ChatMessageData = {
            id: `user_${Date.now()}`,
            type: "user",
            content: text,
            timestamp: new Date(),
        };

        setMessages(prev => [...prev, userMessage]);
        setIsLoading(true);
        _pendingStepsRef.current = [];
        turn.beginLocalTurn();

        try {
            // Transport idempotency key for this submitted turn (reused
            // only for network retries of the same turn).
            const requestId = (typeof crypto !== "undefined" && crypto.randomUUID
                ? crypto.randomUUID()
                : `req_${Date.now()}_${Math.random().toString(36).slice(2)}`);
            const res = await authFetch("/api/chat/message", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    ...authHeaders(),
                },
                body: JSON.stringify({
                    message: text,
                    user_id: userId,
                    session_id: sessionId,
                    request_id: requestId,
                    context: {
                        current_page: router.asPath,
                        // An open canvas (registered into window.atom.canvas)
                        // rides along so the chat can co-edit it — the
                        // backend plans against the durable audit trail.
                        ...(getOpenCanvasChatContext() || {}),
                        conversation_history: messages.slice(-10).map(msg => ({
                            role: msg.type === "user" ? "user" : "assistant",
                            content: msg.content,
                        })),
                    }
                })
            }).catch((): null => null);

            if (res && res.ok) {
                const data = await res.json().catch((): null => null);
                if (data && data.success) {
                    // Attach this turn's buffered WS steps; fall back to the
                    // REST payload's chain-of-thought when the WS steps
                    // didn't carry it (stale socket).
                    const bufferedSteps = _pendingStepsRef.current;
                    _pendingStepsRef.current = [];
                    const restReasoningStep = reasoningTextToStep(data.reasoning);
                    const reasoningTrace: ReasoningStep[] = [
                        ...bufferedSteps,
                        ...(restReasoningStep && !bufferedSteps.some(
                            (s) => (s.thought || "").trim() === (data.reasoning || "").trim()
                        ) ? [restReasoningStep] : []),
                    ];
                    const partialOutcome = explicitPartialOutcome(data.outcome);
                    const assistantMessage: ChatMessageData = {
                        id: `assistant_${Date.now()}`,
                        type: "assistant",
                        content: data.message,
                        timestamp: new Date(),
                        actions: data.suggested_actions?.map((action: string) => ({ label: action, type: 'view_template' as const })) || [],
                        model: data.model,
                        provider: data.provider,
                        reasoning: data.reasoning || undefined,
                        // Train-from-chat: `/teach` confirmation or a detected
                        // directive awaiting one click (backend metadata.teaching).
                        ...(data.metadata?.teaching
                            ? { teaching: data.metadata.teaching }
                            : {}),
                        ...(partialOutcome ? { outcome: partialOutcome } : {}),
                        ...(reasoningTrace.length ? { reasoningTrace } : {}),
                    };
                    // CONVERGE WITH THE STREAM. This turn may already have a
                    // bubble on screen (tokens are broadcast while the POST is
                    // still in flight). The response is the authoritative final
                    // text for that same bubble — replacing it keeps one answer
                    // per turn, in the right place. Appending produced two
                    // bubbles carrying the same reply.
                    const converged = turn.converge(messagesRef.current, {
                        content: data.message,
                        actions: assistantMessage.actions,
                        model: assistantMessage.model,
                        provider: assistantMessage.provider,
                        reasoning: assistantMessage.reasoning,
                        ...(assistantMessage.teaching ? { teaching: assistantMessage.teaching } : {}),
                        ...(assistantMessage.outcome ? { outcome: assistantMessage.outcome } : {}),
                        ...(reasoningTrace.length ? { reasoningTrace } : {}),
                    });
                    if (converged) {
                        setMessages(converged);
                    } else {
                        setMessages(prev => [...prev, assistantMessage]);
                    }
                    // The turn may have co-edited the open canvas; converge it
                    // locally in case the WS broadcast was missed (lib/canvasSync).
                    if (chatTurnTouchedCanvas(data)) {
                        void syncCanvasFromStore(
                            data.metadata?.canvas_edit?.canvas_id
                            || data.metadata?.canvas_action?.canvas_id
                            || undefined,
                        );
                    }
                    return;
                }
            }
            throw new Error("Failed to process message");
        } catch (error) {
            console.error("Error sending message:", error);
            toast({
                title: "Error",
                description: "Failed to process message. Please try again.",
                variant: "error",
            });
            setMessages(prev => [...prev, {
                id: `error_${Date.now()}`,
                type: "assistant",
                content: "Sorry, I encountered an error. Please try again.",
                timestamp: new Date(),
            }]);
        } finally {
            setIsLoading(false);
        }
    };

    const handleActionClick = async (action: ChatAction) => {
        // Handle "Open in Builder" action
        if (action.type === 'open_builder' && action.workflowData) {
            toast({ title: "Opening Builder", description: "Loading your draft..." });
            router.push({
                pathname: '/automation',
                query: { draft: JSON.stringify(action.workflowData) }
            });
            setIsOpen(false);
            return;
        }

        // Handle "View Template" action
        if (action.type === 'view_template' && action.templateId) {
            toast({ title: "Opening Template", description: `Loading template: ${action.templateId}` });
            router.push(`/marketplace?template=${action.templateId}`);
            setIsOpen(false);
            return;
        }

        toast({
            title: "Action Triggered",
            description: `Processing action: ${action.label}`,
        });

        // Implement specific action logic here (execute workflow, etc.)
        // For now, we'll just simulate a response
        if (action.type === 'execute' && action.workflowId) {
            // Call execute API (use apiClient for auth)
            try {
                const { apiClient } = await import('../lib/api-client');
                const response = await apiClient.post("/api/atom-agent/execute-generated", {
                    workflow_id: action.workflowId, input_data: {},
                }) as any;
                const data = response.data || response;
                if (data.success) {
                    toast({ title: "Workflow Started", description: `Execution ID: ${data.execution_id}`, variant: "default" });
                } else {
                    throw new Error(data.error);
                }
            } catch (e) {
                toast({ title: "Execution Failed", description: String(e), variant: "error" });
            }
        }
    };

    const handleNewChat = () => {
        const newSessionId = `session_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;
        setSessionId(newSessionId);
        localStorage.setItem('atom_chat_session_id', newSessionId);
        setMessages([{
            id: "welcome",
            type: "assistant",
            content: 'Hi! I am your Universal ATOM Assistant. 🚀\n\nNew session started.',
            timestamp: new Date(),
        }]);
        toast({ title: "New Chat", description: "Started a fresh conversation." });
    };

    const handleHITLDecision = async (actionId: string, decision: 'approved' | 'rejected') => {
        if (decisionInFlightRef.current || unconfirmedDecision === actionId) return;
        decisionInFlightRef.current = true;
        setDecisionSubmitting(true);
        // Save the original owner's locator BEFORE the decision request. A
        // committed decision whose response is lost must remain inspectable.
        const locator = pendingApproval?.action_id === actionId ? pendingApproval.task_job : null;
        if (principalId && locator && typeof locator.agent_id === 'string'
                && typeof locator.job_id === 'string' && locator.agent_id && locator.job_id) {
            rememberAgentJob(principalId, locator.agent_id, locator.job_id);
            setReviewJob({ principalId, agentId: locator.agent_id, jobId: locator.job_id });
        }
        try {
            const { apiClient } = await import('../lib/api-client');
            const response = await apiClient.post(`/api/agents/approvals/${actionId}`, {
                decision,
            }, { retry: false }) as any;
            const envelope = response.data || response;
            // Axios wraps the body once; the legacy route also wraps its
            // payload in data, while the alias returns the payload directly.
            const data = envelope?.data && typeof envelope.data === 'object'
                ? { ...envelope, ...envelope.data } : envelope;
            if (data.success) {
                const resume = data.resume;
                const continuing = resume?.kind === 'agent_job' && resume?.status === 'scheduled';
                const unverified = resume?.handled && !resume?.resumed && !continuing
                    && !['rejected', 'already_claimed_or_settled'].includes(resume?.status);
                toast({ title: `Action ${decision}`, description: continuing
                    ? 'Permission recorded. Your original task is continuing; completion is not yet confirmed.'
                    : unverified
                        ? 'Decision recorded. The task outcome is unverified; inspect the original run before retrying.'
                        : 'Decision recorded.', variant: "default" });
                setPendingApproval(null);
            } else {
                throw new Error(data.error || "Failed to submit decision");
            }
        } catch {
            setUnconfirmedDecision(actionId);
            toast({ title: "Decision confirmation unavailable",
                description: 'Refresh approvals and inspect the original task before trying again.', variant: "error" });
        } finally {
            decisionInFlightRef.current = false;
            setDecisionSubmitting(false);
            // A GET begun before the decision may honestly show waiting.
            // Re-read after ACK/unknown through the same authorized panel;
            // this remount never re-sends a decision or starts an execution.
            setJobReadRevision(revision => revision + 1);
        }
    };

    const handleMessageFeedback = async (messageId: string, type: 'thumbs_up' | 'thumbs_down', comment?: string) => {
        try {
            // Repointed to the live learning-router feedback endpoint (was
            // /api/reasoning/feedback, which is a different feedback store with
            // no model identity). Carries model/provider so the router can tie
            // feedback to the routing decision. Uses apiClient for auth.
            const ratedMessage = messages.find(m => m.id === messageId);
            const { apiClient } = await import('../lib/api-client');
            await apiClient.post("/api/chat/feedback", {
                message_id: messageId,
                feedback: type,
                comment: comment,
                model: ratedMessage?.model,
                provider: ratedMessage?.provider,
                session_id: sessionId,
                // The thinking behind the rated reply — training signal
                // (backend also falls back to persisted message metadata).
                reasoning: ratedMessage?.reasoning
                    || (ratedMessage?.reasoningTrace || [])
                        .map(s => s.thought || "").filter(Boolean).join("\n\n")
                    || undefined,
            });
            // Fire the toast AFTER the POST resolves so the user isn't told
            // "thanks" if the feedback actually failed.
            toast({
                title: comment ? "Correction Received" : (type === 'thumbs_up' ? "Helpful" : "Flagged"),
                description: comment ? "We'll use this to improve." : "Thanks for your feedback!",
            });
        } catch (e) {
            console.error("Feedback failed", e);
        }
    };

    const handleRegenerate = async (messageId: string) => {
        // Find the assistant message being regenerated and the user message
        // that preceded it, so we can re-send the original prompt.
        const idx = messages.findIndex(m => m.id === messageId);
        if (idx < 0 || isLoading) return;
        let userIdx = idx - 1;
        while (userIdx >= 0 && messages[userIdx].type !== 'user') userIdx -= 1;
        if (userIdx < 0) return;
        const originalPrompt = messages[userIdx].content;

        // Record an implicit negative signal for the response being regenerated.
        try {
            const ratedMessage = messages[idx];
            const { apiClient } = await import('../lib/api-client');
            await apiClient.post("/api/chat/feedback", {
                message_id: messageId,
                feedback: "thumbs_down",
                comment: "regenerated",
                model: ratedMessage?.model,
                provider: ratedMessage?.provider,
                session_id: sessionId,
            });
        } catch {
            // Non-fatal.
        }

        // Remove the old exchange and re-send the original prompt.
        setMessages(prev => prev.slice(0, userIdx));
        await handleSendMessage(originalPrompt);
    };

    // Canvas detail has its own full-height co-editor chat panel, so the
    // floating launcher is redundant and can intercept its Send button.
    // Gate at render so hook order and widget state stay stable across routes.
    if (router.pathname === "/canvas/[id]") {
        return null;
    }

    return (
        <div className="fixed top-1 right-16 z-50 sm:bottom-6 sm:top-auto sm:right-6">
            <Popover open={isOpen} onOpenChange={setIsOpen}>
                <PopoverTrigger asChild>
                    <Button
                        className="relative h-10 w-10 p-0 rounded-full shadow-xl bg-blue-600 hover:bg-blue-700 text-white transition-all duration-300 sm:h-14 sm:w-14 sm:px-4 sm:py-2"
                        onClick={() => setIsOpen(true)}
                        aria-label={((pendingApproval || pendingProposals) && !isOpen) ? 'Messages — review needed' : 'Open ATOM Assistant'}
                    >
                        <MessageSquare className="h-6 w-6 text-white" />
                        {/* Unread-style indicator: an agent is blocked on an
                            approval OR a data-trigger proposal awaits review
                            while the widget is collapsed. Keeps the HITL gate
                            visible without opening chat. */}
                        {(pendingApproval || pendingProposals) && !isOpen && (
                            <span
                                data-testid="approval-indicator"
                                className="absolute -top-1 -right-1 flex h-4 w-4 items-center justify-center"
                            >
                                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-red-400 opacity-75" />
                                <span className="relative inline-flex h-3 w-3 rounded-full bg-red-500 border-2 border-white" />
                            </span>
                        )}
                    </Button>
                </PopoverTrigger>
                <PopoverContent
                    className="w-[calc(100vw_-_2rem)] max-w-[380px] h-[calc(100dvh_-_4.5rem)] max-h-[600px] p-0 mr-4 mb-2 shadow-2xl border-border/50 backdrop-blur-sm sm:w-[450px] sm:max-w-none sm:h-[600px] sm:max-h-[min(600px,calc(100dvh_-_6rem))]"
                    side="top"
                    align="end"
                    collisionPadding={8}
                >
                    <div className="flex flex-col h-full bg-background/95">
                        {/* Header */}
                        <div className="flex items-center justify-between p-4 border-b bg-muted/30">
                            <div className="flex items-center gap-2">
                                <div className="h-2 w-2 rounded-full bg-green-500 animate-pulse" />
                                <h3 className="font-semibold text-sm">ATOM Assistant</h3>
                            </div>
                            <div className="flex items-center gap-1">
                                <Button variant="ghost" size="icon" className="h-8 w-8" onClick={handleNewChat} title="New Chat">
                                    <Trash2 className="h-4 w-4 text-muted-foreground" />
                                </Button>
                                <Button variant="ghost" size="icon" className="h-8 w-8" onClick={() => setIsOpen(false)}>
                                    <X className="h-4 w-4 text-muted-foreground" />
                                </Button>
                            </div>
                        </div>

                        {/* Messages */}
                        <div className="flex-1 min-h-0 overflow-y-auto p-4 scrollbar-thin scrollbar-thumb-muted scrollbar-track-transparent">
                            {historyError && messages.length <= 1 && (
                                <div className="flex items-center gap-2 px-3 py-2 mb-2 rounded-lg border border-destructive/40 bg-destructive/10 text-xs">
                                    <AlertCircle className="h-4 w-4 text-destructive shrink-0" />
                                    <span className="flex-1">Couldn&apos;t load chat history.</span>
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        className="h-7 px-2 text-xs"
                                        onClick={() => {
                                            setHistoryError(false);
                                            if (sessionId) loadSessionHistory(sessionId, buildWelcomeMessage());
                                        }}
                                    >
                                        Retry
                                    </Button>
                                </div>
                            )}
                            {messages.map((msg, idx) => (
                                <ChatMessage
                                    key={`${msg.id}-${idx}`}
                                    message={msg}
                                    onActionClick={handleActionClick}
                                    onFeedback={handleMessageFeedback}
                                    onRegenerate={handleRegenerate}
                                />
                            ))}
                            {isLoading && (
                                <div className="flex items-center gap-2 text-xs text-muted-foreground ml-2">
                                    <div className="h-2 w-2 bg-primary/50 rounded-full animate-bounce" style={{ animationDelay: '0ms' }} />
                                    <div className="h-2 w-2 bg-primary/50 rounded-full animate-bounce" style={{ animationDelay: '150ms' }} />
                                    <div className="h-2 w-2 bg-primary/50 rounded-full animate-bounce" style={{ animationDelay: '300ms' }} />
                                    Thinking...
                                </div>
                            )}
                            {reviewJob && reviewJob.principalId === principalId && (
                                <AgentJobWaitPanel
                                    key={`${principalId}:${reviewJob.agentId}:${reviewJob.jobId}:${jobReadRevision}`}
                                    agentId={reviewJob.agentId}
                                    jobId={reviewJob.jobId}
                                    onMessage={turn.socket.onMessage}
                                    onForget={() => {
                                        forgetAgentJobIfCurrent(reviewJob.principalId, reviewJob.agentId, reviewJob.jobId);
                                        setReviewJob(null);
                                    }}
                                />
                            )}
                            <div ref={messagesEndRef} />
                        </div>

                        {/* HITL Approval Banner */}
                        {pendingApproval && (
                            <div className="mx-4 mb-2 p-3 border-2 border-yellow-200 rounded-lg bg-yellow-50">
                                <div className="flex items-center gap-2 text-yellow-800 font-medium text-sm mb-2">
                                    <AlertCircle className="h-4 w-4" />
                                    Approval Required
                                </div>
                                <p className="text-xs text-yellow-700 mb-2">
                                    <strong>Action:</strong> {pendingApproval.tool}<br />
                                    <strong>Reason:</strong> {pendingApproval.reason}
                                </p>
                                {unconfirmedDecision === pendingApproval.action_id && (
                                    <p className="text-xs text-yellow-800 mb-2" role="status">
                                        Decision confirmation is unavailable. Inspect the original task and reload approvals before deciding again.
                                    </p>
                                )}
                                <div className="flex gap-2">
                                    <Button size="sm" disabled={decisionSubmitting || unconfirmedDecision === pendingApproval.action_id} onClick={() => handleHITLDecision(pendingApproval.action_id, 'approved')}>
                                        Approve
                                    </Button>
                                    <Button size="sm" variant="destructive" disabled={decisionSubmitting || unconfirmedDecision === pendingApproval.action_id} onClick={() => handleHITLDecision(pendingApproval.action_id, 'rejected')}>
                                        Reject
                                    </Button>
                                </div>
                            </div>
                        )}

                        {/* Agent Action Proposal banner (INTERN data triggers
                            held for review). Decisions stay on /approvals —
                            approving EXECUTES an agent action, which deserves
                            the full queue's context, not a one-click chip. */}
                        {pendingProposals && (
                            <div className="mx-4 mb-2 p-3 border-2 border-violet-200 rounded-lg bg-violet-50">
                                <div className="flex items-center gap-2 text-violet-800 font-medium text-sm mb-1">
                                    <AlertCircle className="h-4 w-4" />
                                    Agent {pendingProposals.count === 1 ? "proposal" : "proposals"} awaiting review
                                </div>
                                <p className="text-xs text-violet-700 mb-2">
                                    {pendingProposals.count} data-trigger {pendingProposals.count === 1 ? "proposal is" : "proposals are"} held for your decision.
                                    {pendingProposals.latest ? ` Latest: “${pendingProposals.latest}”` : ""}
                                </p>
                                <Button size="sm" onClick={() => router.push("/approvals")}>
                                    Review
                                </Button>
                            </div>
                        )}

                        {/* Input */}
                        <ChatInput onSendMessage={handleSendMessage} isLoading={isLoading} />
                    </div>
                </PopoverContent>
            </Popover>
        </div>
    );
}
