"use client";

import React, { useState, useEffect, useCallback, useRef, useMemo } from "react";
import Head from "next/head";
import Link from "next/link";
import { useRouter } from "next/router";
import { useSession } from "next-auth/react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { Send, ArrowLeft, RefreshCw, History, Trash2, GraduationCap, MessageSquare, ShieldCheck, Bot } from "lucide-react";
import { CanvasPanel } from "@/components/canvas/CanvasPanel";
import { normalizeCanvasComponent } from "@/components/canvas/canvasType";
import { CanvasVersionHistory } from "@/components/canvas/CanvasVersionHistory";
import { isCanvasContentFrame } from "@/lib/canvasFrame";
import { MiniAppHarness } from "@/components/canvas/MiniAppHarness";
import { TrainingPanel } from "@/components/canvas/TrainingPanel";
import { JourneyPanel } from "@/components/canvas/JourneyPanel";
import { AutonomyPanel } from "@/components/canvas/AutonomyPanel";
import { AgentAttachModal } from "@/components/canvas/AgentAttachModal";
import { CanvasCoordinationPanel } from "@/components/canvas/CanvasCoordinationPanel";
import { CanvasDataSection } from "@/components/canvas/CanvasDataSection";
import { CanvasCapabilityPanel } from "@/components/canvas/CanvasCapabilityPanel";
import { ResizableDivider } from "@/components/ui/ResizableDivider";
import { useResizablePanel } from "@/hooks/useResizablePanel";
import ChatMarkdown from "@/components/canvas/ChatMarkdown";
import { listCanvasAgents, type CanvasAgent } from "@/lib/canvas-api";
import { ChatFeedbackControls, ChatFeedbackType } from "@/components/canvas/ChatFeedbackControls";
import { useWebSocket } from "@/hooks/useWebSocket";
import { ReasoningChain, type ReasoningStep } from "@/components/Agents/ReasoningChain";
import { reasoningTextToStep } from "@/components/GlobalChat/ChatMessage";
import { fetchSessionTrace, submitVerifiedStepFeedback } from "@/lib/agent-trace-api";
import { useUserRole } from "@/lib/user-role";
import { useFeedbackIntent } from "@/hooks/useFeedbackIntent";
import { clearCanvasFeedback, recoverCanvasFeedback, recoverAgentFeedback } from "@/lib/agent-feedback-api";
import { useCanvasStateRegistration } from "@/hooks/useCanvasStateRegistration";
import { getCurrentUserId } from "@/lib/identity";
import type { CanvasTrainingContext } from "@/lib/maturity-api";
import {
    TeachingNotice,
    type TeachingNoticeData,
} from "@/components/chat/TeachingNotice";

/**
 * A new goal starter can arrive as a bare task-brief marker:
 * `content === { goal_run_directive: "<nonblank text>" }`. Treat ANY other
 * content field (including one added by a later metadata/audit action) as
 * authored canvas content, so the reviewer status never masks a real draft.
 */
function goalRunDirectiveBrief(content: unknown): string | null {
    if (!content || typeof content !== "object" || Array.isArray(content)) return null;
    const keys = Object.keys(content);
    if (keys.length !== 1 || keys[0] !== "goal_run_directive") return null;
    const directive = (content as Record<string, unknown>).goal_run_directive;
    return typeof directive === "string" && directive.trim() ? directive : null;
}

interface CanvasMessage {
    id: string;
    type: "user" | "assistant" | "system";
    content: string;
    timestamp: Date;
    /** True while reply tokens are still arriving over the WebSocket. */
    streaming?: boolean;
    // Training feedback state + attribution for the feedback calls.
    feedback?: ChatFeedbackType | null;
    model?: string | null;
    provider?: string | null;
    // Reasoning steps for THIS reply (live-captured from agent_step_update)
    // + the identifiers step-level training feedback needs.
    reasoningTrace?: ReasoningStep[];
    /** The model's chain-of-thought for this reply (training + drawer). */
    reasoning?: string;
    executionId?: string;
    agentId?: string;
    /** Company playbooks that guided this reply's canvas edit (P3 transparency). */
    matchedPlaybooks?: { id: string; name: string }[];
    /** Train-from-chat: a `/teach` confirmation, or a detected directive
     * awaiting one-click confirmation (backend metadata.teaching). */
    teaching?: TeachingNoticeData;
}

export default function CanvasDetailPage() {
    const router = useRouter();
    // Consulted for authenticated grading identity only — never the legacy
    // browser-local userId below.
    const { data: session, status: sessionStatus } = useSession();
    // Direct URL loads in dev can serve the route shell with an EMPTY
    // router.query (observed live 2026-08-31: __NEXT_DATA__.query:{} →
    // canvasId undefined → loadCanvas bails before clearing `loading` → the
    // page spins on "Loading canvas…" forever; client-side navigation from
    // the canvases list always worked). window.location.pathname is
    // authoritative for /canvas/[id] — but ONLY after mount: using it
    // during the hydration render made the client's first output differ
    // from the server HTML ("Canvas undefined" vs "Canvas e7249…") and
    // blew up hydration itself (Recoverable Error: text content does not
    // match). Mount-gated, the first render matches the server, then the
    // id resolves.
    const routerId = router.query?.id;
    const [mounted, setMounted] = useState(false);
    useEffect(() => setMounted(true), []);
    const canvasId = (Array.isArray(routerId) ? routerId[0] : routerId)
        || (mounted ? window.location.pathname.split("/")[2] : undefined);
    const { userId: backendFeedbackViewerId } = useUserRole({ allowCookieAuth: true });
    const feedbackViewerId = backendFeedbackViewerId || (sessionStatus === 'authenticated' ? session?.user?.id : null) || null;
    const clearFeedbackIntent = useFeedbackIntent(feedbackViewerId, canvasId ?? null, 'canvas-clear');

    // Legacy identity for the existing chat/history/WS callers below. It is
    // NOT grading authority: grading identity comes only from the canonical
    // projected backend session (lib/backend-current-session.ts).
    const userId = typeof window !== "undefined" ? (localStorage.getItem("user_id") || getCurrentUserId()) : getCurrentUserId();
    // Authenticated grading owner, taken from the projected backend session
    // user. The projection explicitly allows null tenant/workspace scope and
    // neither it nor the canvas conventions agree a page-local "default", so
    // withhold the principal rather than fabricate one.
    const gradingPrincipal =
        sessionStatus === "authenticated" &&
        session?.user?.id &&
        session.user.tenant_id &&
        session.user.workspace_id
            ? {
                tenantId: session.user.tenant_id,
                workspaceId: session.user.workspace_id,
                userId: session.user.id,
            }
            : undefined;
    // Editor state belongs to one grading owner on one canvas. Key only the
    // mini-app harness so an owner/app change remounts the editor without
    // disturbing the canvas document, chat, or other panels.
    const miniAppEditorKey = `${gradingPrincipal?.tenantId ?? ""}:${gradingPrincipal?.workspaceId ?? ""}:${gradingPrincipal?.userId ?? ""}:${canvasId ?? ""}`;

    // Canvas state
    const [canvasData, setCanvasData] = useState<any>(null);
    const [loading, setLoading] = useState(true);
    const [showHistory, setShowHistory] = useState(false);

    // The vertical border between the canvas view and the side chat is
    // draggable: shove it left for a small chat, right for a large one. The
    // width persists per browser so a "small chat" survives a reload.
    const sidePanel = useResizablePanel({
        defaultWidth: 320,
        minWidth: 260,
        maxWidth: 900,
        side: "right",
        storageKey: "atom.canvas.sidePanelWidth",
    });

    // Chat panel state
    const [messages, setMessages] = useState<CanvasMessage[]>([]);
    // CanvasPanel registers a flush of its pending autosave here; every chat
    // send awaits it first — the co-editor plans against the durable store,
    // and an unsaved composer edit ("i added my signature, adjust" inside
    // the autosave debounce window) was invisible to the agent, which then
    // planned from the pre-edit snapshot and clobbered the user's work
    // (observed live 2026-09-02).
    const panelFlushRef = useRef<(() => Promise<void>) | null>(null);
    const attachmentRef = useRef<((canvasId: string, actorId: string, agentId: string) => void) | null>(null);
    const beforeAttachRef = useRef<(() => (() => void)) | null>(null);
    const registerPanelFlush = useCallback((fn: () => Promise<void>) => {
        panelFlushRef.current = fn;
    }, []);
    // Mirror for async helpers (late-reply polling) that must read the
    // current transcript without re-creating handleSendMessage per render.
    const messagesRef = useRef<CanvasMessage[]>([]);
    useEffect(() => { messagesRef.current = messages; }, [messages]);
    const [historyRuns, setHistoryRuns] = useState<any[]>([]);
    const [chatInput, setChatInput] = useState("");
    // Auto-grow the co-editor composer to fit multi-line messages.
    const chatInputRef = useRef<HTMLTextAreaElement>(null);
    useEffect(() => {
        const el = chatInputRef.current;
        if (el) {
            el.style.height = 'auto';
            el.style.height = `${el.scrollHeight}px`;
        }
    }, [chatInput]);
    const [isAgentResponding, setIsAgentResponding] = useState(false);
    // Transient confirmation under the chat input after a feedback submit.
    const [feedbackNotice, setFeedbackNotice] = useState<string | null>(null);
    // Session continuity: the panel used to send session_id "new" on EVERY
    // turn, so each message started a disconnected conversation. The canvas→
    // session association is DB-backed (CanvasContext, written by the chat
    // route on every canvas turn) so it survives refreshes AND works across
    // devices/browsers; ?session= (arrived via chat) still wins as the
    // explicit navigation intent.
    const [chatSessionId, setChatSessionId] = useState<string | null>(null);
    // History hydration is best-effort over a network that restarts under
    // the page (backend restarts take 15–20s; axios's 1s/2s/4s retries lose
    // that race). On ultimate failure the panel must SAY so — a silent
    // fresh-looking "💬 Ask the agent" placeholder read as a wiped
    // conversation (observed live 2026-09-10).
    const [historyLoadError, setHistoryLoadError] = useState(false);
    const hydratedSessionRef = useRef<string | null>(null);
    // Thumbs choices restored from the canvas context (survive refresh);
    // keyed by assistant message input_summary — exactly what the feedback
    // call sends as the stable message identity.
    const [restoredFeedback, setRestoredFeedback] = useState<Record<string, { feedback_type: ChatFeedbackType; comment?: string }> | null>(null);

    // Resolve the panel's session: ?session= wins, else the server-side
    // binding for this canvas. Extracted so the websocket-reconnect effect
    // can re-run it after a backend restart (the binding fetch may itself
    // have been a casualty of the bounce).
    //
    // Returns the resolved id: the setChatSessionId calls below only land on
    // the NEXT render, so a caller that awaits this and then reads the state
    // (or its ref) still sees the pre-restart value — usually null right
    // after a restart, which silently skipped the reconnect re-pull.
    const resolveChatSession = useCallback(async (): Promise<string | null> => {
        const fromQuery =
            router.query.session && router.query.session !== "new"
                ? (router.query.session as string)
                : null;
        if (!canvasId || typeof window === "undefined") return fromQuery;
        if (fromQuery) setChatSessionId(fromQuery);
        try {
            const { apiClient } = await import("../../lib/api-client");
            const resp = await apiClient.get(`/api/canvas/${canvasId}/context`);
            const snap = (resp as any).data || resp;
            const state = snap?.current_state || snap?.data?.current_state;
            const bound = state?.chat_session_id;
            if (bound) setChatSessionId(bound);
            // Persisted thumbs state (keyed by assistant message
            // input_summary) — applied to restored messages at hydration.
            if (state?.chat_feedback) {
                setRestoredFeedback(state.chat_feedback as Record<string, { feedback_type: ChatFeedbackType; comment?: string }>);
            }
            return bound || fromQuery;
        } catch {
            // No context/binding yet — the panel starts a new
            // conversation on first send; the binding appears after it.
            return fromQuery;
        }
    }, [canvasId, router.query.session]);

    useEffect(() => {
        resolveChatSession();
    }, [resolveChatSession]);

    // Hydrate the panel transcript from the session store so a refresh
    // doesn't wipe the co-editing conversation (same pattern as
    // GlobalChatWidget's loadSessionHistory). Extracted so the
    // reconnect effect and the error affordance's Retry can re-run it.
    const hydrateHistory = useCallback(async (sid: string | null) => {
        if (!sid || hydratedSessionRef.current === sid) return;
        hydratedSessionRef.current = sid;
        try {
            const { apiClient } = await import("../../lib/api-client");
            const resp = await apiClient.get(
                `/api/chat/history/${sid}?user_id=${userId}`
            );
            const data = (resp as any).data || resp;
            const rebuilt: CanvasMessage[] = [];
            for (const h of data?.messages || []) {
                const ts = new Date(h.timestamp || Date.now());
                if (typeof h.message === "string" && h.message.trim()) {
                    rebuilt.push({
                        id: `hu_${rebuilt.length}`,
                        type: "user",
                        content: h.message,
                        timestamp: ts,
                    });
                }
                const ai = h?.response?.message;
                if (typeof ai === "string" && ai.trim()) {
                    // Restore the thumbs state recorded on the canvas
                    // context — keyed by the same input_summary slice
                    // the feedback call sends (stable across refresh).
                    const restored = restoredFeedback?.[ai.slice(0, 200)];
                    rebuilt.push({
                        id: `ha_${rebuilt.length}`,
                        type: "assistant",
                        content: ai,
                        timestamp: ts,
                        feedback: restored?.feedback_type ?? null,
                    });
                }
            }
            if (rebuilt.length > 0) setMessages(rebuilt);
            setHistoryLoadError(false);
        } catch (err: any) {
            if (err?.response?.status === 403) {
                // Stale/dead session id owned elsewhere — clear the state so
                // the next send starts fresh instead of reusing it. (The
                // server binding is not deleted: the id may be valid again
                // later, e.g. after a transient history-store failure; a
                // later turn rebinds.)
                setChatSessionId(null);
                hydratedSessionRef.current = null;
            } else {
                // Network/5xx after axios's own retries: the session binding
                // is fine — surface the failure instead of masquerading as a
                // fresh conversation, and allow a retry.
                hydratedSessionRef.current = null;
                setHistoryLoadError(true);
            }
        }
    }, [userId, restoredFeedback]);

    useEffect(() => {
        hydrateHistory(chatSessionId);
    }, [chatSessionId, hydrateHistory]);

    // Restored sessions: the reasoning steps of PAST canvas turns were
    // persisted all along (AgentReasoningStep) but never surfaced. Pull the
    // session trace once so supervisors can review + rate old runs too.
    useEffect(() => {
        if (!chatSessionId || typeof window === "undefined") return;
        let cancelled = false;
        (async () => {
            try {
                const { runs } = await fetchSessionTrace(chatSessionId, 5);
                if (!cancelled && runs?.length) setHistoryRuns(runs);
            } catch {
                // trace API is AGENT_VIEW-gated; non-viewers just lose history
            }
        })();
        return () => { cancelled = true; };
    }, [chatSessionId]);

    // Apply restored thumbs to whatever assistant messages are loaded —
    // separate from hydration so it works regardless of which fetch
    // (context vs. history) resolves first.
    useEffect(() => {
        if (!restoredFeedback) return;
        setMessages(prev => prev.map(m =>
            m.type === "assistant" && m.feedback == null
                ? { ...m, feedback: restoredFeedback[m.content.slice(0, 200)]?.feedback_type ?? null }
                : m
        ));
    }, [restoredFeedback]);

    // WebSocket — this page consumes USER-scoped broadcasts: every canvas
    // write arrives as `canvas:update` on `user:{userId}` (canvas_crud_tool
    // / canvas_tool), streaming tokens as `chat_token*`, plus the
    // session-scoped fan-out variant the orchestrator uses when a chat
    // session is bound; `workspace:default` carries the agent reasoning
    // steps. The hook does NOT auto-subscribe to anything (a stale comment
    // here claimed it did): with no channels passed, every user:* broadcast
    // found zero subscribers and the page only showed the agent's response
    // after a manual refresh (backend logged 9k "EMPTY channel" warnings).
    const wsChannels = useMemo(
        () => [
            ...(userId ? [`user:${userId}`] : []),
            ...(userId && chatSessionId ? [`user:${userId}:session:${chatSessionId}`] : []),
            "workspace:default",
        ],
        [userId, chatSessionId]
    );
    const { lastMessage, isConnected, onMessage } = useWebSocket({ initialChannels: wsChannels });

    // Reconnect-triggered chat re-hydration. The websocket auto-reconnects
    // (unlimited attempts in useWebSocket) when the backend restarts, but
    // the transcript/binding fetched BEFORE the restart stays stale or
    // failed silently — a restart left this panel on the fresh-conversation
    // placeholder with zero refetches until a manual reload (observed live
    // 2026-09-10). A socket false→true transition AFTER the initial mount
    // connect is the signal the backend bounced: re-resolve the binding and
    // re-pull the transcript. Guarded against clobbering a live turn.
    const chatSessionIdRef = useRef(chatSessionId);
    useEffect(() => { chatSessionIdRef.current = chatSessionId; }, [chatSessionId]);
    const isAgentRespondingRef = useRef(false);
    useEffect(() => { isAgentRespondingRef.current = isAgentResponding; }, [isAgentResponding]);
    // Turn ownership: the reply streams over the WS and can finish LONG before
    // the POST resolves (the server keeps doing verify-panel + feature routing
    // + outcome/episode writes after the last token, 10–40s on heavy turns).
    // The composer used to stay disabled for that whole tail, so the panel
    // read as "still responding" even though the answer was on screen. The
    // active turn id lets the WS `chat_token_done` release the composer, and
    // stops a stale POST's finally from clearing a NEWER turn's state.
    const turnSeqRef = useRef(0);
    const activeTurnRef = useRef<number | null>(null);
    const wsPrevConnectedRef = useRef<boolean | null>(null); // null = unobserved
    const chatRehydrateInFlightRef = useRef(false);

    useEffect(() => {
        const prev = wsPrevConnectedRef.current;
        wsPrevConnectedRef.current = isConnected;
        // Fire ONLY on a genuine false→true transition. Effect re-runs from
        // dependency changes (callback identities) with isConnected still
        // true are no-ops — without the prev check every such re-run would
        // refetch the transcript.
        if (prev === null || prev === isConnected || !isConnected) return;
        if (chatRehydrateInFlightRef.current || isAgentRespondingRef.current) return;
        chatRehydrateInFlightRef.current = true;
        (async () => {
            try {
                // Hydrate from the freshly-resolved id directly: setChatSessionId
                // only lands on the next render, so reading the state/ref here
                // would still see the pre-restart value (usually null) and skip
                // the re-pull.
                const sid = (await resolveChatSession()) || chatSessionIdRef.current;
                if (sid) {
                    hydratedSessionRef.current = null; // allow the re-pull
                    await hydrateHistory(sid);
                }
            } finally {
                chatRehydrateInFlightRef.current = false;
            }
        })();
    }, [isConnected, resolveChatSession, hydrateHistory]);

    const retryChatHistory = useCallback(() => {
        setHistoryLoadError(false);
        if (chatSessionId) {
            hydratedSessionRef.current = null;
            hydrateHistory(chatSessionId);
        } else {
            // The binding resolution itself may have been the casualty.
            resolveChatSession();
        }
    }, [chatSessionId, hydrateHistory, resolveChatSession]);


    // Training panel state: the sidebar hosts the co-editor chat and the
    // agent training panel (approve, teach, score, graduate) side by side.
    const [sideTab, setSideTab] = useState<"chat" | "training" | "journey" | "autonomy">("chat");
    useEffect(() => {
        if (router.query.side === "training") setSideTab("training");
    }, [router.query.side]);
    // Keep the co-editor transcript pinned to the newest message. sideTab is
    // a dependency because switching tabs UNMOUNTS the chat list — the end
    // anchor goes null with it, so returning to the Chat tab remounts the
    // list scrolled to the TOP. Without re-running this effect on the tab
    // change the user lands on the first message instead of the latest.
    const chatEndRef = useRef<HTMLDivElement>(null);
    const chatTabMountedRef = useRef(sideTab === "chat");
    useEffect(() => {
        if (sideTab !== "chat") {
            chatTabMountedRef.current = false;
            return;
        }
        // Instant jump when the list just remounted (it sits at the top);
        // smooth follow for new messages while the tab stays open.
        const behavior = chatTabMountedRef.current ? "smooth" : "auto";
        chatTabMountedRef.current = true;
        chatEndRef.current?.scrollIntoView({ behavior });
    }, [messages, isAgentResponding, sideTab]);
    const [trainingCtx, setTrainingCtx] = useState<CanvasTrainingContext | null>(null);
    const feedbackAgentId = (typeof router.query.agent_id === 'string' ? router.query.agent_id : undefined) || trainingCtx?.agent?.id;
    const agentFeedbackIntent = useFeedbackIntent(feedbackViewerId, feedbackAgentId ?? null, 'agent', canvasId);
    const feedbackGestureLock = useRef<string | null>(null);
    const [feedbackGestureBusy, setFeedbackGestureBusy] = useState<string | null>(null);
    const trainingFeedbackScope = useRef('');
    trainingFeedbackScope.current = JSON.stringify([feedbackViewerId, canvasId, feedbackAgentId]);
    // Playbook drafts awaiting review (Playbook Journey P1) — badges the
    // Training tab so corrections that drafted rules are visible from Chat.
    const [playbookDraftCount, setPlaybookDraftCount] = useState(0);

    // The canvas's hires (explicit attachments) — step 2 of the journey.
    // A hire must be attached before data can be loaded (the Load data bar
    // and the backend 409 gate both enforce it), and its identity feeds the
    // co-editor chat, the training panel, and the hire badge.
    const [canvasAgents, setCanvasAgents] = useState<CanvasAgent[]>([]);
    const [agentsLoaded, setAgentsLoaded] = useState(false);
    const [attachOpen, setAttachOpen] = useState(false);
    // Bumped after an attach so the training-context effect re-resolves
    // (the explicit attachment is now its first resolution candidate).
    const [attachNonce, setAttachNonce] = useState(0);

    const loadCanvasAgents = useCallback(async () => {
        if (!canvasId) return;
        try {
            const agents = await listCanvasAgents(canvasId as string);
            setCanvasAgents(agents || []);
        } catch {
            setCanvasAgents([]);
        } finally {
            setAgentsLoaded(true);
        }
    }, [canvasId]);

    useEffect(() => {
        void loadCanvasAgents();
    }, [loadCanvasAgents]);

    const handleAgentAttached = useCallback((_agent: CanvasAgent) => {
        void loadCanvasAgents();
        setAttachNonce(n => n + 1);
        if (canvasId && feedbackViewerId) {
            attachmentRef.current?.(canvasId, feedbackViewerId, String(_agent.agent_id));
        }
    }, [loadCanvasAgents, canvasId, feedbackViewerId]);

    // The canvas's hire must be known on the CHAT tab too, not just when the
    // training panel is opened — the co-editor chat runs as this agent
    // (persona, tier behavior, learning mode when not yet mature). The panel
    // re-fetches on its own mount; this just resolves identity up front.
    useEffect(() => {
        if (!canvasId || typeof window === "undefined") return;
        let cancelled = false;
        (async () => {
            try {
                const { getCanvasTrainingContext } = await import("../../lib/maturity-api");
                const ctx = await getCanvasTrainingContext(
                    canvasId as string,
                    (router.query.agent_id as string) || undefined
                );
                if (!cancelled && ctx?.agent) setTrainingCtx(ctx);
            } catch {
                // No resolvable hire — chat runs as the platform assistant.
            }
        })();
        return () => { cancelled = true; };
    }, [canvasId, router.query.agent_id, attachNonce]);

    // Register canvas state for AI accessibility
    const canvasState = canvasData ? {
        type: canvasData.canvas_type || "generic",
        component: canvasData.canvas_type || "generic",
        title: canvasData.title || canvasId as string,
        data: canvasData.content,
        // Training read-back: the agent can see it is being trained on this
        // canvas, by whom, and in which session.
        ...(trainingCtx?.agent ? {
            training: {
                agent_id: trainingCtx.agent.id,
                session_id: trainingCtx.linked_session?.id ?? null,
                tier: trainingCtx.agent.tier,
            },
        } : {}),
    } : null;
    useCanvasStateRegistration(canvasId as string, canvasState as any);

    // Load canvas content by ID
    const loadCanvas = useCallback(async () => {
        if (!canvasId) return;
        try {
            const { apiClient } = await import("../../lib/api-client");
            const resp = await apiClient.get(`/api/canvas/${canvasId}`);
            const data = (resp as any).data || resp;
            if (data.success !== false) {
                // Derive the version from the append-only audit trail: each
                // content revision appends a row, matching the v{n} badge that
                // the chat flow shows. Event-only rows (mini_app_run) are in
                // the history but are NOT content versions. Prefer the server's
                // additive count; older payloads only carry count/history, so
                // fall back to the previous all-rows behavior.
                let version: number | undefined;
                try {
                    const hist = await apiClient.get(`/api/canvas/${canvasId}/history`);
                    const histData = (hist as any).data || hist;
                    const rows = Array.isArray(histData?.history) ? histData.history : [];
                    const hasRestorableFlags = rows.some(
                        (h: any) => typeof h?.restorable === "boolean"
                    );
                    const count = histData?.content_version_count
                        ?? (hasRestorableFlags
                            ? rows.filter((h: any) => h.restorable).length
                            : (histData?.count ?? rows.length));
                    if (typeof count === "number" && count > 0) {
                        version = count;
                    }
                } catch {
                    // History is best-effort; version badge simply stays hidden.
                }
                setCanvasData({ ...data, version });
            }
        } catch (e) {
            console.error("Failed to load canvas:", e);
        } finally {
            setLoading(false);
        }
    }, [canvasId]);

    useEffect(() => {
        loadCanvas();
    }, [loadCanvas]);

    // Training-session canvases ARE the supervised pass — open straight onto
    // the training tab so the supervisor can teach/score without hunting.
    useEffect(() => {
        if (canvasData?.content?.type === "training_session") setSideTab("training");
    }, [canvasData?.content?.type]);

    // (chatSessionIdRef lives with the reconnect-triggered re-hydration
    // effect above — this WS handler shares it: step events are filtered by
    // the chat session, which is set asynchronously — a state read here
    // would be a stale closure.)

    // Listen for live canvas updates via WebSocket.
    // DELIVERY: this handler registers through the socket's onMessage
    // listener instead of reading the `lastMessage` state slot. The slot
    // coalesces under a fast frame burst — a streamed reply emits hundreds
    // of chat_token frames and every frame landing between two render
    // commits was silently dropped before the effect ran, rendering the
    // reply with whole chunks missing (the "garbled" bubble, observed live
    // 2026-09-06 on this page while the stored reply was clean). The
    // listener fires for EVERY frame, in arrival order.
    const handleWsMessage = useCallback((raw: any) => {
        if (!raw) return;
        const msg = typeof raw === "string" ? JSON.parse(raw) : raw;

        // Reasoning steps for the co-editor chat — the SAME events the main
        // chat's workspace panel consumes. The orchestrator records these on
        // canvas turns (edit planning, governance gates, actions) and
        // persists AgentReasoningStep rows, so capturing them here closes
        // the training gap: every canvas turn's reasoning is visible AND
        // thumb-rateable like regular chat.
        if (msg.type === "agent_step_update") {
            const payload = msg.data ?? msg;
            const rawStep = payload?.step && typeof payload.step === "object" ? payload.step : null;
            if (!rawStep) return;
            const evtSession = payload.session_id ?? rawStep.session_id;
            const activeSession = chatSessionIdRef.current;
            if (evtSession && activeSession && evtSession !== activeSession) return;
            const observation = rawStep.observation ?? rawStep.output ?? "";
            const step = {
                type: rawStep.type ?? rawStep.step_type ?? "step",
                // content renders first in ReasoningStepItem — on canvas turns
                // the observation IS the substance (gate decisions, edit
                // results), so it outranks the thought line.
                content: observation || rawStep.thought || undefined,
                thought: rawStep.thought,
                action: rawStep.action,
                observation,
                step: rawStep.step_number ?? rawStep.step,
            } as unknown as ReasoningStep;
            const executionId = String(payload.execution_id ?? rawStep.execution_id ?? "live");
            const wireAgentId = payload.agent_id ?? msg.agent_id;
            // Steps belong to the message they streamed alongside. Only a
            // STILL-STREAMING assistant message is this turn's reply — every
            // finished one is an earlier turn, and appending to the newest of
            // those put this turn's trace under the preceding message
            // (observed live 2026-09-07). When the turn's bubble doesn't exist
            // yet, create it ON DEMAND seeded with the step: the first token
            // then adopts it (see the chat_token handler), so every step lands
            // on exactly one message with no buffer/flush round-trip.
            // The execution_id scopes the pairing: a concurrent run (another
            // tab on the same session) or a late frame from an earlier run
            // must not splice its steps into this turn's trace.
            setMessages(prev => {
                const next = [...prev];
                for (let i = next.length - 1; i >= 0; i--) {
                    if (next[i].type === "assistant") {
                        if (next[i].streaming === true) {
                            if (next[i].executionId && next[i].executionId !== executionId && next[i].executionId !== "live" && executionId !== "live") {
                                return prev;
                            }
                            next[i] = {
                                ...next[i],
                                executionId,
                                agentId: next[i].agentId ?? wireAgentId,
                                reasoningTrace: [...(next[i].reasoningTrace || []), step],
                            };
                            return next;
                        }
                        if (executionId !== "live" && next[i].executionId === executionId) {
                            // Late steps of an ALREADY-FINISHED turn belong on
                            // that turn's own trace — an orphan placeholder
                            // here rendered as a permanent EMPTY bubble
                            // ("Reasoning Process (N steps)" with no reply;
                            // observed live 2026-09-08: the co-editor turn's
                            // trailing observation landed after chat_token_done).
                            next[i] = {
                                ...next[i],
                                reasoningTrace: [...(next[i].reasoningTrace || []), step],
                            };
                            return next;
                        }
                        break;
                    }
                }
                return [...next, {
                    id: `pending_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
                    type: "assistant" as const,
                    content: "",
                    timestamp: new Date(),
                    streaming: true,
                    executionId,
                    agentId: wireAgentId,
                    reasoningTrace: [step],
                }];
            });
            return;
        }

        // STREAMED REPLY: the backend broadcasts reply tokens over this
        // socket as they generate — render them into a live assistant bubble
        // so time-to-first-content is seconds, not the full generation.
        if (msg.type === "chat_token" || msg.type === "chat_token_done") {
            const data = msg.data || {};
            // First-message race: tokens arrive BEFORE the POST response
            // sets chatSessionId (the server creates the session id). Only
            // filter once the panel knows its session.
            if (msg.type === "chat_token" && chatSessionIdRef.current && data.session_id !== chatSessionIdRef.current) return;
            // Turn scoping: the server stamps each frame with the turn's
            // execution id. Two turns can overlap on ONE session (two tabs,
            // or an API client driving the same conversation — live
            // 2026-09-08), and every frame then hit the SAME session-keyed
            // bubble: interleaved text, overwritten replies, and a
            // retire-on-finished path that materialized a DUPLICATE bubble
            // per extra done frame. Frames are routed to their own turn's
            // bubble whenever the id is present; frames without one fall
            // back to the legacy session-keyed behavior.
            const frameExec = typeof data.execution_id === "string" && data.execution_id ? data.execution_id : undefined;
            setMessages(prev => {
                const streamId = `stream_${data.session_id}`;
                // A done frame for a turn whose bubble ALREADY finished is a
                // re-fired/duplicate frame — finalizing again re-ran the
                // retire path and produced a second bubble with the same
                // reply text (observed live 2026-09-08). Ignore it.
                if (frameExec && msg.type === "chat_token_done") {
                    const alreadyDone = prev.find(m => m.type === "assistant" && m.executionId === frameExec && m.streaming !== true);
                    if (alreadyDone) return prev;
                }
                const existing = prev.find(m => m.id === streamId);
                // A reasoning step may have arrived before the first token and
                // created this turn's placeholder bubble (pending_…, still
                // streaming, empty content). ADOPT it instead of opening a
                // second bubble — its trace (and its position under the right
                // question) carries over. A placeholder belonging to a
                // DIFFERENT turn is left alone (its turn owns it). Any
                // finished bubble holding the session's stream id is retired
                // first so ids stay unique.
                const placeholderIdx = prev.findIndex(m =>
                    m.type === "assistant" && m.streaming === true && m.id.startsWith("pending_"));
                if (placeholderIdx >= 0 && !existing?.streaming) {
                    const ph = prev[placeholderIdx];
                    if (frameExec && ph.executionId && ph.executionId !== "live" && ph.executionId !== frameExec) {
                        // Someone else's turn placeholder — skip adoption and
                        // let the turn-scoped branches below place this frame.
                        // (Falls through: existing is undefined here.)
                    } else {
                        const adopted: CanvasMessage = {
                            ...ph,
                            id: streamId,
                            executionId: frameExec ?? ph.executionId,
                        };
                        if (msg.type === "chat_token_done") {
                            const finalContent = String(data.content ?? "");
                            if (finalContent) {
                                adopted.content = finalContent;
                                adopted.streaming = false;
                            }
                        } else {
                            adopted.content = adopted.content + String(data.delta ?? "");
                        }
                        const next = prev.map(m => {
                            if (m.id === streamId) {
                                return { ...m, id: `a_${m.timestamp.getTime()}_${Math.random().toString(36).slice(2, 7)}` };
                            }
                            return m;
                        });
                        next[placeholderIdx] = adopted;
                        return next;
                    }
                }
                // The stream id is session-keyed, so it is REUSED across
                // turns. A bubble with that id that already FINISHED belongs
                // to a previous turn: appending this turn's reply into it
                // rendered the answer under the WRONG question and left the
                // newest question visually unanswered (observed live
                // 2026-09-02: turn 3's reply overwrote turn 2's bubble).
                // Retire the finished bubble (unique permanent id, stays
                // where it was rendered) and open a fresh stream bubble at
                // the end of the thread for this turn. `!== true` (not
                // `=== false`) so a bubble the done event created without
                // the flag also counts as finished. Same for a STILL-
                // STREAMING bubble tagged with a DIFFERENT turn's execution
                // id — that's a concurrent turn's live bubble; this frame
                // must open its own.
                const belongsToOtherTurn = !!(
                    existing && frameExec && existing.executionId &&
                    existing.executionId !== "live" && existing.executionId !== frameExec
                );
                if (existing && (existing.streaming !== true || belongsToOtherTurn)) {
                    const retired = { ...existing, id: `a_${existing.timestamp.getTime()}_${Math.random().toString(36).slice(2, 7)}` };
                    const fresh: CanvasMessage = { id: streamId, type: "assistant", content: "", timestamp: new Date(), streaming: true, executionId: frameExec };
                    if (msg.type === "chat_token_done") {
                        const finalContent = String(data.content ?? "");
                        if (!finalContent) return [...prev.map(m => (m.id === streamId ? retired : m))];
                        fresh.content = finalContent;
                        fresh.streaming = false;
                    } else {
                        fresh.content = String(data.delta ?? "");
                    }
                    return [...prev.map(m => (m.id === streamId ? retired : m)), fresh];
                }
                if (msg.type === "chat_token_done") {
                    const finalContent = String(data.content ?? (existing?.content ?? ""));
                    if (!finalContent) return prev.filter(m => m.id !== streamId);
                    if (existing) {
                        return prev.map(m => (m.id === streamId ? { ...m, content: finalContent, streaming: false, executionId: m.executionId ?? frameExec } : m));
                    }
                    return [...prev, { id: streamId, type: "assistant" as const, content: finalContent, timestamp: new Date(), executionId: frameExec }];
                }
                const delta = String(data.delta ?? "");
                if (existing) {
                    return prev.map(m => (m.id === streamId ? { ...m, content: m.content + delta, executionId: m.executionId ?? frameExec } : m));
                }
                return [...prev, { id: streamId, type: "assistant" as const, content: delta, timestamp: new Date(), streaming: true, executionId: frameExec }];
            });
            // The reply is complete — release the composer now instead of
            // waiting for the POST (the server's post-reply tail is not the
            // user's answer). Same session guard as the token filter above so
            // a concurrent turn on ANOTHER panel/session can't clear this one.
            if (msg.type === "chat_token_done") {
                const doneSession = String(data.session_id || "");
                if (!doneSession || !chatSessionIdRef.current || doneSession === chatSessionIdRef.current) {
                    activeTurnRef.current = null;
                    setIsAgentResponding(false);
                }
            }
            return;
        }

        if (msg.type === "canvas:update" || msg.type === "canvas:present") {
            const data = msg.data || msg;
            // mini_app_state broadcasts are consumed by the MiniAppHarness (live
            // state preview) — they must NOT overwrite the rendered canvas content.
            if (data.action === "mini_app_state") return;
            if (data.canvas_id === canvasId && data.action !== "close") {
                // Event frames (email_send status, mini_app_state, …) ride the
                // same channel without carrying canvas content. Applying them
                // as content replaced the user's draft with a {status, payload}
                // blob (observed live 2026-08-31: a failed send made the open
                // email draft vanish). The durable store is untouched.
                if (!isCanvasContentFrame(data)) return;
                setCanvasData((prev: any) => ({
                    ...prev,
                    content: data.data || data.content,
                    title: data.title || prev?.title,
                    canvas_type: data.component || data.canvas_type || prev?.canvas_type,
                    revision_audit_id: data.revision_audit_id,
                }));
            }
            if (data.action === "close" && data.canvas_id === canvasId) {
                setCanvasData(null);
            }
        }
    }, [canvasId]);

    useEffect(() => onMessage(handleWsMessage), [onMessage, handleWsMessage]);

    // Toggle the version-history slide-out. Fetching + restore live in the
    // shared CanvasVersionHistory component (the chat-page host uses it too).
    const loadHistory = () => setShowHistory(!showHistory);

    // Delete canvas
    const handleDelete = async () => {
        if (!canvasId) return;
        if (!confirm("Delete this canvas? The audit history is preserved.")) return;
        try {
            const { apiClient } = await import("../../lib/api-client");
            await apiClient.delete(`/api/canvas/${canvasId}`);
            router.push("/canvas");
        } catch (e) {
            console.error("Delete failed:", e);
        }
    };

    // Send message to agent about this canvas
    const handleSendMessage = async () => {
        if (!chatInput.trim()) return;
        const userMsg: CanvasMessage = {
            id: `u_${Date.now()}`,
            type: "user",
            content: chatInput,
            timestamp: new Date(),
        };
        setMessages(prev => {
            // Retire any lingering stream bubble from the PREVIOUS turn
            // before this turn's user message lands. The stream id is
            // session-keyed, so a bubble that survived its turn (socket died
            // before chat_token_done — it stays stuck mid-stream) would
            // otherwise swallow the NEXT turn's reply and render it under
            // the wrong question. Renamed here it stays visible where it
            // was, and this turn's tokens open a fresh bubble. The same
            // goes for on-demand step placeholders (pending_…): still
            // streaming only means the turn never resolved — a finished
            // turn's bubble is never streaming.
            const retired = prev.map(m => (
                m.type === "assistant" && m.streaming === true
                    ? { ...m, id: `a_${m.timestamp.getTime()}_${Math.random().toString(36).slice(2, 7)}` }
                    : m
            ));
            return [...retired, userMsg];
        });
        setChatInput("");
        // Claim this turn before any await: the WS done frame or the POST's
        // finally may clear isAgentResponding, and only the LATEST turn owns
        // it (a slow POST for turn N must not clear turn N+1's spinner).
        const turnId = ++turnSeqRef.current;
        // EXECUTION IDENTITY for late-reply recovery (2026-09-24 review
        // item 4): the backend stamps every WS frame and the persisted
        // assistant row with this turn's execution id — recovery must
        // match the EXACT execution, not 'latest unseen by session'.
        const turnExecIdRef = { current: undefined as string | undefined };
        activeTurnRef.current = turnId;
        setIsAgentResponding(true);
        // Persist any pending composer edit BEFORE the turn reads the canvas:
        // the agent's view of the draft is the durable store, not this page's
        // local state (flush is a no-op when nothing is pending).
        try {
            await panelFlushRef.current?.();
        } catch {
            // The agent reads durable content. A failed save cannot be
            // ignored, or it would act on the older document. Keep the
            // unsubmitted prompt available without dispatching a turn.
            if (activeTurnRef.current === turnId) {
                activeTurnRef.current = null;
                setIsAgentResponding(false);
                setChatInput(current => current || userMsg.content);
                setMessages(prev => [...prev.filter(m => m.id !== userMsg.id), {
                    id: `save_unconfirmed_${turnId}`,
                    type: "system",
                    content: "The document save is not confirmed. Your message has not been sent. Review or save your changes first.",
                    timestamp: new Date(),
                }]);
            }
            return;
        }

        try {
            const { apiClient } = await import("../../lib/api-client");
            // Expanded-from-chat canvases coordinate with the SAME agent and
            // the SAME conversation: session keeps continuity, agent_id keeps
            // the hire's persona, role-aware memory and tier behavior. On
            // standalone canvases the training panel's resolved agent fills
            // the identity in (audit-row provenance).
            const fromChat = router.query.from === "chat";
            const agentId = (router.query.agent_id as string) || trainingCtx?.agent?.id || undefined;
            // Transport idempotency key for this submitted turn (reused
            // only for network retries of the same turn).
            const requestId = (typeof crypto !== "undefined" && crypto.randomUUID
                ? crypto.randomUUID()
                : `req_${Date.now()}_${Math.random().toString(36).slice(2)}`);
            const resp = await apiClient.post("/api/chat/message", {
                message: chatInput,
                user_id: userId,
                session_id: chatSessionId || (fromChat ? (router.query.session as string) : undefined) || "new",
                agent_id: agentId,
                request_id: requestId,
                context: {
                    current_page: `/canvas/${canvasId}`,
                    canvas_id: canvasId,
                    canvas_type: canvasData?.canvas_type,
                    canvas_title: canvasData?.title,
                    canvas_content: canvasData?.content,
                    agent_id: agentId,
                    conversation_history: messages.slice(-5).map(m => ({
                        role: m.type === "user" ? "user" : "assistant",
                        content: m.content,
                    })),
                },
            }, {
                // The agent loop (LLM + canvas summary + embeddings) regularly
                // exceeds the global 10s axios timeout — same override the
                // main chat uses (useChatInterface). Without it the reply is
                // generated server-side but the UI already showed "Could not
                // reach the agent", and the auto-retry re-fired the request.
                // Local 8B assessment turns (selection + grounded review +
                // guards) can exceed the old 120 s client bound. The backend's
                // ATOM_CHAT_TURN_BUDGET_SECONDS remains the hard stop; give the
                // served boundary room to receive the validated result.
                timeout: 300000,
                // @ts-ignore
                retry: false,
            });
            const data = (resp as any).data || resp;
            if (data.session_id && data.session_id !== "new") {
                setChatSessionId(data.session_id);
            }
            if (typeof data.execution_id === "string" && data.execution_id) {
                turnExecIdRef.current = data.execution_id;
            }
            if (data.success && data.message) {
                // The authoritative reply either FINALIZES the streamed
                // bubble (same session) or appends a fresh assistant message
                // (no-stream fallback) — never both, which duplicated every
                // streamed reply (observed live 2026-09-01). Both branches
                // fall back to the response's chain-of-thought when the WS
                // steps didn't carry it (stale socket) so the "Reasoning
                // Process" drawer always has the turn's thinking.
                const restReasoningStep = reasoningTextToStep(data.reasoning);
                const streamId = `stream_${data.session_id}`;
                // The turn's execution id (backend-stamped): finalization may
                // only touch bubbles belonging to THIS turn. A concurrent
                // turn on the same session owns the session-keyed stream id
                // otherwise, and the response overwrote the other turn's
                // live reply (observed live 2026-09-08: duplicated/garbled
                // replies on the last message).
                const respExec = typeof data.execution_id === "string" && data.execution_id ? data.execution_id : undefined;
                const mine = (m: CanvasMessage) => !respExec || !m.executionId || m.executionId === "live" || m.executionId === respExec;
                // P3 transparency: company playbooks that guided this edit
                // (chat_routes maps the orchestrator's `data` to `metadata`).
                const matchedPlaybooks = data.metadata?.canvas_edit?.matched_playbooks;
                // Train-from-chat: a `/teach` confirmation, or a detected
                // directive awaiting one-click confirmation — rendered inline
                // under the reply that produced it.
                const teaching = data.metadata?.teaching as TeachingNoticeData | undefined;
                setMessages(prev => {
                    const streamed = prev.find(m => m.id === streamId && mine(m));
                    if (streamed) {
                        return prev.map(m => (m.id === streamed.id ? {
                            ...m,
                            content: data.message,
                            streaming: false,
                            executionId: m.executionId ?? respExec,
                            model: data.model ?? m.model ?? null,
                            provider: data.provider ?? m.provider ?? null,
                            reasoning: data.reasoning ?? m.reasoning ?? undefined,
                            reasoningTrace: m.reasoningTrace?.length
                                ? m.reasoningTrace
                                : (restReasoningStep ? [restReasoningStep] : m.reasoningTrace),
                            ...(matchedPlaybooks ? { matchedPlaybooks } : {}),
                            ...(teaching ? { teaching } : {}),
                        } : m));
                    }
                    const noStreamTrace = restReasoningStep ? [restReasoningStep] : undefined;
                    // The streamed bubble can be missed on a session-id
                    // mismatch; when a step-created placeholder exists it IS
                    // this turn's reply — finalize it rather than appending a
                    // second assistant row (the 2026-09-01 duplication shape).
                    // Only a placeholder from THIS turn qualifies — a foreign
                    // turn's placeholder is filled by its own response.
                    const placeholder = [...prev].reverse().find(m =>
                        m.type === "assistant" && m.streaming === true && m.id.startsWith("pending_") && mine(m));
                    if (placeholder) {
                        return prev.map(m => (m.id === placeholder.id ? {
                            ...m,
                            id: `a_${m.timestamp.getTime()}_${Math.random().toString(36).slice(2, 7)}`,
                            content: data.message,
                            streaming: false,
                            executionId: m.executionId && m.executionId !== "live" ? m.executionId : respExec,
                            model: data.model ?? m.model ?? null,
                            provider: data.provider ?? m.provider ?? null,
                            reasoning: data.reasoning ?? m.reasoning ?? undefined,
                            ...(noStreamTrace && !m.reasoningTrace?.length ? { reasoningTrace: noStreamTrace } : {}),
                            ...(matchedPlaybooks ? { matchedPlaybooks } : {}),
                            ...(teaching ? { teaching } : {}),
                        } : m));
                    }
                    return [...prev, {
                        id: `a_${Date.now()}`,
                        type: "assistant",
                        content: data.message,
                        timestamp: new Date(),
                        // Attribution for the message-level feedback call.
                        model: data.model ?? null,
                        provider: data.provider ?? null,
                        reasoning: data.reasoning || undefined,
                        executionId: respExec,
                        ...(noStreamTrace ? { reasoningTrace: noStreamTrace } : {}),
                        ...(matchedPlaybooks ? { matchedPlaybooks } : {}),
                        ...(teaching ? { teaching } : {}),
                    }];
                });
                // The WS canvas:update broadcast is the primary live carrier,
                // but a stale socket silently drops it — an auth-expiry close
                // never reconnects while the JWT lives in localStorage, and a
                // throttled background tab can miss frames — leaving the reply
                // claiming an edit the canvas never shows (observed live:
                // audit row + broadcast landed, page stayed on the old draft).
                // Both handled turns flag themselves in the response
                // (metadata.canvas_edit.updated / metadata.canvas_action —
                // chat_routes maps the orchestrator's `data` to `metadata`);
                // re-fetch from the audit trail so the canvas converges even
                // when the broadcast was missed. Focus moved to the chat
                // input on send, so the composer's onBlur already flushed
                // pending autosave — the durable store holds the newest
                // draft at this point.
                if (data.metadata?.canvas_edit?.updated || data.metadata?.canvas_action) {
                    loadCanvas();
                }
            } else if (data.error_code === "no_llm_provider") {
                // Terminal provider failure — credit exhaustion reaches
                // here too (failure_reason=provider_credits_exhausted,
                // recovery_url=/settings/billing). The static "not
                // configured" text lied for that case (wrong cause, wrong
                // remedy): render the backend's truthful message, keeping
                // the unconfigured fallback when none came. Parity with
                // useChatInterface's no_llm_provider branch.
                setMessages(prev => [...prev, {
                    id: "sys",
                    type: "system",
                    content: `⚠️ ${data.message || "No AI provider configured. Add an API key in Settings."}`,
                    timestamp: new Date(),
                }]);
            } else {
                // Unsuccessful replies must still surface — a silent spinner
                // that ends with no message reads as "chat is broken".
                setMessages(prev => [...prev, {
                    id: `sys_${Date.now()}`,
                    type: "system",
                    content: `⚠️ ${data.message || "The agent could not handle that request."}`,
                    timestamp: new Date(),
                }]);
            }
        } catch (e: any) {
            // Long agent turns can outlive this request: the backend keeps
            // working and PERSISTS the reply even after the browser gives up
            // (observed live 2026-08-31: the panel showed "Could not reach
            // the agent" for a turn whose finished reply sat in chat history
            // — a page reload made it "magically" appear). On timeout-shaped
            // failures (no response / abort / 504), poll the durable history
            // briefly for the late reply before declaring failure. Real 4xx
            // responses skip the poll — retrying those is pointless.
            const timedOut = !e?.response || e?.code === "ECONNABORTED" || e?.response?.status === 504;
            let lateReply: CanvasMessage | null = null;
            const sid = timedOut
                ? chatSessionId || (router.query.from === "chat" ? (router.query.session as string) : undefined)
                : undefined;
            if (sid) {
                const { apiClient } = await import("../../lib/api-client");
                // Research-grade turns legitimately run 4-5+ minutes (live
                // 2026-09-08: a bandsaw web-research turn was persisted at
                // ~4.7 min — after the 120s request timeout AND the old 60s
                // poll had both given up, so the panel showed "Could not
                // reach the agent" for a reply that landed seconds later).
                // Poll the durable history for ~5 minutes after the request
                // gives up: 5s cadence for the first minute, then 15s.
                for (let attempt = 0; attempt < 28 && !lateReply; attempt++) {
                    await new Promise(r => setTimeout(r, attempt < 12 ? 5000 : 15000));
                    try {
                        const resp = await apiClient.get(
                            `/api/chat/history/${sid}?user_id=${userId}`,
                            { timeout: 10000 },
                        );
                        const data = (resp as any).data || resp;
                        const rows: any[] = data?.messages || [];
                        // EXACT-EXECUTION MATCH FIRST (2026-09-24
                        // review item 4): a row carrying this turn's
                        // execution id IS the late reply, even if its
                        // text duplicates an earlier turn's (repeated
                        // asks). Legacy rows without an id fall back to
                        // the unseen-by-content rule.
                        const execMatch = turnExecIdRef.current
                            ? [...rows].reverse().find(
                                r => r?.role === "assistant"
                                    && r?.execution_id === turnExecIdRef.current
                                    && typeof r?.response?.message === "string"
                                    && r.response.message.trim())
                            : undefined;
                        const lastAi = execMatch ?? [...rows].reverse().find(
                            r => r?.role === "assistant" && typeof r?.response?.message === "string" && r.response.message.trim(),
                        );
                        const content = lastAi?.response?.message;
                        // Only accept an assistant message the panel
                        // isn't already showing (the guard keeps a
                        // previous turn's reply from being re-rendered).
                        if (content && !messagesRef.current.some(m => m.type === "assistant" && m.content === content)) {
                            lateReply = {
                                id: `a_${Date.now()}`,
                                type: "assistant",
                                content,
                                timestamp: new Date(lastAi?.timestamp || Date.now()),
                                model: (lastAi as any)?.model ?? null,
                                provider: (lastAi as any)?.provider ?? null,
                            };
                        }
                    } catch {
                        // History hiccup mid-poll — keep trying.
                    }
                }
            }
            if (lateReply) {
                setMessages(prev => {
                    // The timed-out turn's stream bubble can still be on
                    // screen (the turn outlived the request and chat_token_done
                    // was missed with the socket). Retire it — renamed like the
                    // new-turn retire in the WS handler — so the authoritative
                    // late reply doesn't sit under a permanently "streaming"
                    // partial bubble (observed live 2026-09-06: the garbled
                    // partial stream stayed above the clean late reply).
                    const retired = sid
                        ? prev.map(m => (m.id === `stream_${sid}`
                            ? { ...m, id: `a_${m.timestamp.getTime()}_${Math.random().toString(36).slice(2, 7)}`, streaming: false }
                            : m))
                        : prev;
                    return [...retired, lateReply!];
                });
                setChatSessionId(prev => prev || sid!);
            } else {
                // Stage the failure honestly (2026-09-25 review item 4): a
                // timeout with a pollable session means the poll ran and
                // found no late reply; a timeout with no session never
                // polled; a real HTTP error is a failed turn — none of them
                // may wear the others' message. Request-security rejections
                // carry their category in the 400 body ("Invalid request
                // content", rejected_rule) — surface it instead of implying
                // the agent was unreachable.
                const errData: any = e?.response?.data;
                const rejection =
                    typeof errData?.error === "string" && errData.error !== "Proxy error"
                        ? errData.error
                        : typeof errData?.detail === "string"
                            ? errData.detail
                            : undefined;
                const rejectionRule =
                    typeof errData?.rejected_rule === "string"
                        ? ` (rule: ${errData.rejected_rule})`
                        : "";
                const failureDetail = !timedOut
                    ? `request failed with agent error ${e?.response?.status ?? "unknown"}${rejection ? `: ${rejection}${rejectionRule}` : ""}`
                    : sid
                        ? `no completed reply recovered within the poll window${turnExecIdRef.current ? ` (turn ${turnExecIdRef.current.slice(0, 8)})` : ""}`
                        : "request timed out before a session was established; no poll ran";
                setMessages(prev => [...prev, {
                    id: "err",
                    type: "system",
                    content: `⚠️ Could not reach the agent: ${failureDetail}. Please try again.`,
                    timestamp: new Date(),
                }]);
            }
        } finally {
            // Only the turn that still owns the spinner may clear it — the WS
            // done frame may already have released it, and a newer turn may
            // have taken over.
            if (activeTurnRef.current === turnId) {
                activeTurnRef.current = null;
                setIsAgentResponding(false);
            }
        }
    };

    // Thumbs/note feedback on an assistant reply — the "chat for training"
    // channel. Two loops, two calls:
    // - /api/reasoning/feedback is the TRAINING loop: governance stores an
    //   AgentFeedback row, adjudicates it, and moves the agent's confidence
    //   + learning log (same endpoint AgentWorkspace uses per step).
    // - /api/chat/feedback keeps the model-routing learner in parity with
    //   the main chat (best-effort; the backend never errors it either).
    // A note submits as thumbs_down + text (corrective) so adjudication
    // reads the polarity; clicking the already-chosen thumb just clears it.
    const handleFeedback = async (msg: CanvasMessage, type: ChatFeedbackType, comment?: string) => {
        const scope = trainingFeedbackScope.current;
        if (feedbackGestureLock.current === scope || clearFeedbackIntent.hasPending()
            || (feedbackAgentId && agentFeedbackIntent.hasPending())) return;
        feedbackGestureLock.current = scope;
        setFeedbackGestureBusy(scope);
        const recordRouterFeedback = async (): Promise<"recorded" | "disabled" | "unknown"> => {
            try {
                const { apiClient } = await import("../../lib/api-client");
                const { data } = await apiClient.post("/api/chat/feedback", {
                    message_id: msg.id, feedback: type, comment, model: msg.model ?? undefined,
                    provider: msg.provider ?? undefined, session_id: chatSessionId ?? undefined,
                    reasoning: msg.reasoning || undefined,
                }, { retry: false });
                if (data?.success === true && data?.recorded === true) return "recorded";
                if (data?.recorded === false && data?.reason === "learning_router_disabled") return "disabled";
                return "unknown";
            } catch { return "unknown"; }
        };
        try {
            if (!comment && msg.feedback === type) {
                if (!canvasId) return;
                const result = await clearFeedbackIntent.submit(operationId => clearCanvasFeedback(
                    canvasId, operationId, msg.content.slice(0, 200), feedbackViewerId ?? undefined));
                if (result && trainingFeedbackScope.current === scope)
                    setMessages(prev => prev.map(m => m.id === msg.id ? { ...m, feedback: null } : m));
                return;
            }
            if (clearFeedbackIntent.blocked || (feedbackAgentId && agentFeedbackIntent.blocked)) return;
            setFeedbackNotice(null);
            if (feedbackAgentId) {
                const result = await agentFeedbackIntent.submit(operationId => submitVerifiedStepFeedback({
                    agentId: feedbackAgentId, runId: chatSessionId || "canvas", stepIndex: -1,
                    stepContent: { input_summary: msg.content.slice(0, 200), canvas_id: canvasId,
                        // The legacy thought field is the reviewed subject.
                        // Reply feedback judges the visible answer, not an
                        // optional reasoning stream or its absence.
                        source: "canvas_chat", thought: msg.content, reasoning: msg.reasoning }, feedbackType: type, comment,
                }, operationId, feedbackViewerId ?? undefined));
                if (!result || trainingFeedbackScope.current !== scope) return;
                setMessages(prev => prev.map(m => m.id === msg.id ? { ...m, feedback: type } : m));
                setFeedbackNotice("Agent feedback recorded.");
                // This independent, best-effort observation must not keep a
                // verified training choice locked or change its later UI.
                void recordRouterFeedback();
                return;
            }
            const routingResult = await recordRouterFeedback();
            if (trainingFeedbackScope.current !== scope) return;
            if (!feedbackAgentId && routingResult === "recorded")
                setMessages(prev => prev.map(m => m.id === msg.id ? { ...m, feedback: type } : m));
            setFeedbackNotice(feedbackAgentId ? "Agent feedback recorded."
                : routingResult === "recorded" ? "Model-routing feedback recorded. No agent training feedback was submitted."
                  : routingResult === "disabled" ? "Model-routing feedback is turned off. No agent feedback was submitted."
                    : "Model-routing confirmation is unavailable. No agent feedback was submitted.");
        } finally {
            if (feedbackGestureLock.current === scope) {
                feedbackGestureLock.current = null;
                setFeedbackGestureBusy(current => current === scope ? null : current);
            }
        }
    };

    const refreshCurrentFeedbackChoices = async () => {
        const scope = trainingFeedbackScope.current;
        try {
            const { apiClient } = await import("../../lib/api-client");
            const response = await apiClient.get(`/api/canvas/${canvasId}/context`, { retry: false });
            const body = response.data;
            const state = body?.current_state ?? body?.data?.current_state;
            if (!state || typeof state !== 'object') throw new Error('Current choice unavailable');
            if (trainingFeedbackScope.current !== scope) return;
            const choices = state.chat_feedback ?? {};
            setMessages(prev => prev.map(message => ({ ...message,
                feedback: choices[message.content.slice(0, 200)]?.feedback_type ?? null })));
        } catch {
            if (trainingFeedbackScope.current === scope) setFeedbackNotice("Original feedback confirmed. Reload to refresh the current choice.");
        }
    };

    const handleRecoverTrainingFeedback = async () => {
        if (!feedbackAgentId) return;
        const result = await agentFeedbackIntent.recover(operationId => recoverAgentFeedback(feedbackAgentId, operationId));
        if (result) await refreshCurrentFeedbackChoices();
    };

    const handleRecoverFeedbackClear = async () => {
        if (!canvasId) return;
        const result = await clearFeedbackIntent.recover(operationId => recoverCanvasFeedback(canvasId, operationId));
        if (result) await refreshCurrentFeedbackChoices();
    };

    // Email canvases persist {to, cc, subject, body} in the audit trail; the
    // CanvasPanel email composer reads `metadata` from the message payload,
    // so derive it here or the To/Cc/Subject fields render empty on
    // /canvas/{id}.
    const emailMetadata =
        canvasData?.canvas_type === "email" && canvasData.content && typeof canvasData.content === "object"
            ? {
                to: canvasData.content.to || "",
                cc: canvasData.content.cc || "",
                subject: canvasData.content.subject || "",
            }
            : undefined;

    // Reviewer evidence for a goal starter that has only its bare task brief:
    // derived from the current content so a real replacement clears it
    // naturally, while metadata/event frames leave it untouched.
    const goalStarterBrief = goalRunDirectiveBrief(canvasData?.content);

    // A marker-only goal starter is not a draft. Open document/markdown
    // starters on a blank editable body instead of dumping the directive
    // marker JSON into the editor. The directive stays visible above as the
    // title/status until a real draft is confirmed.
    const goalStarterComponent = canvasData
        ? normalizeCanvasComponent(canvasData.canvas_type)
        : null;
    const emptyTextStarter = !!goalStarterBrief
        && (goalStarterComponent === "document" || goalStarterComponent === "markdown");

    // A confirmed guarded save for THIS starter replaces the marker with its
    // saved body + revision. Bail when another canvas is displayed, the
    // binding moved on (a callback from an old page can outlive navigation and
    // match another same-title brief), or a newer payload has already
    // cleared/replaced the same marker.
    const starterRevision = canvasData?.revision_audit_id;
    const handleEmptyStarterSaved = useCallback((saved: {
        canvasId: string;
        content: string;
        revision?: string;
    }) => {
        setCanvasData((prev: any) => {
            if (!prev || saved.canvasId !== canvasId || saved.canvasId !== prev.canvas_id) return prev;
            if (prev.revision_audit_id !== starterRevision) return prev;
            if (!goalStarterBrief || goalRunDirectiveBrief(prev.content) !== goalStarterBrief) return prev;
            return {
                ...prev,
                content: { content: saved.content },
                ...(saved.revision ? { revision_audit_id: saved.revision } : {}),
            };
        });
    }, [canvasId, goalStarterBrief, starterRevision]);

    const canvasLastMessage = canvasData ? {
        type: "canvas:update",
        data: {
            action: "present",
            // File-bound office canvases (content.office_file) render the
            // editable OfficeFileCanvas; format → component names — note
            // xlsx maps to office_EXCEL (the naive `office_${format}`
            // produced "office_xlsx", which no component case handles, so
            // excel canvases fell to the raw-JSON fallback). Audit-sourced
            // content carries the office_* component name directly.
            component: canvasData.content?.office_file
                ? (({ xlsx: "office_excel", docx: "office_word", pptx: "office_pptx" } as Record<string, string>)[canvasData.content.format] || `office_${canvasData.content.format || "docx"}`)
                : (typeof canvasData.content?.component === "string" && canvasData.content.component.startsWith("office_"))
                    ? canvasData.content.component
                    : (canvasData.canvas_type || "markdown"),
            canvas_id: canvasId,
            // Marker-only text starters open empty; every other canvas keeps
            // its exact content payload.
            data: emptyTextStarter ? { content: "" } : canvasData.content,
            title: canvasData.title,
            version: canvasData.version,
            revision_audit_id: canvasData.revision_audit_id,
            ...(emailMetadata ? { metadata: emailMetadata } : {}),
        },
    } : lastMessage;

    return (
        // _app.tsx already wraps every non-standalone page in <Layout> — a
        // second wrapper here rendered a duplicate navigation sidebar.
        <>
            <Head>
                {/* Single-string child: `X | Atom` as JSX children renders an
                    ARRAY into <title>, which fails hydration and froze the
                    page on its SSR shell ("Loading canvas…" forever). */}
                <title>{`${canvasData?.title || "Canvas"} | Atom`}</title>
            </Head>
            <div className="h-full min-h-0 min-w-0 flex flex-col">
                {/* Canvas header bar */}
                <div
                    className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 border-b px-2 py-2 shrink-0 sm:px-4"
                    data-testid="canvas-detail-header"
                >
                    <div className="contents min-w-0 md:flex md:items-center md:gap-3">
                        {router.query.from === "chat" && (
                            <Button
                                variant="ghost"
                                size="sm"
                                data-testid="canvas-back-to-chat"
                                title={router.query.agent_id ? "Back to the agent chat" : "Back to chat"}
                                onClick={() => {
                                    const agentId = router.query.agent_id;
                                    router.push(agentId ? `/chat?agent_id=${agentId}` : "/chat");
                                }}
                            >
                                <ArrowLeft className="h-4 w-4 mr-1" /> Back to chat
                            </Button>
                        )}
                        <Link href="/canvas">
                            <Button variant="ghost" size="sm">
                                <ArrowLeft className="h-4 w-4 mr-1" /> All Canvases
                            </Button>
                        </Link>
                        {/* canvasId comes from the URL: the client router
                            initializes it BEFORE hydration while the server
                            shell rendered "Canvas undefined" — a legitimate
                            text mismatch, suppressed for this element only. */}
                        <h1
                            suppressHydrationWarning
                            title={canvasData?.title || `Canvas ${canvasId}`}
                            className="order-first w-full min-w-0 basis-full whitespace-normal break-words [overflow-wrap:anywhere] text-base font-semibold leading-tight max-h-16 overflow-y-auto md:order-none md:w-auto md:basis-auto md:max-w-xs md:max-h-none md:overflow-hidden md:whitespace-nowrap md:text-ellipsis md:text-lg lg:max-w-md"
                        >
                            {canvasData?.title || `Canvas ${canvasId}`}
                        </h1>
                        {canvasData?.canvas_type && (
                            <span className="text-[10px] uppercase bg-muted px-1.5 py-0.5 rounded text-muted-foreground">
                                {canvasData.canvas_type}
                            </span>
                        )}
                        {/* No explicit attachment yet? Offer the attach
                            action right in the header — data loading stays
                            gated until the hire is attached (even when a
                            hire is resolvable from chat provenance). */}
                        {agentsLoaded && canvasAgents.length === 0 && (
                            <Button
                                variant="outline"
                                size="sm"
                                className="h-7 shrink-0 text-xs"
                                onClick={() => setAttachOpen(true)}
                                data-testid="add-agent-button"
                            >
                                <Bot className="h-3.5 w-3.5 mr-1" />
                                {trainingCtx?.agent ? "Attach agent" : "Add agent"}
                            </Button>
                        )}
                        {/* The hire attached to this canvas: name · category
                            (sales, …) · maturity tier · confidence — visible
                            to the end user without opening the training tab. */}
                        {trainingCtx?.agent && (
                            <span
                                data-testid="canvas-hire-badge"
                                title={`${trainingCtx.agent.name || "Hire"} — ${trainingCtx.agent.domain || "general"} · ${trainingCtx.agent.tier || "student"} · ${Math.round((trainingCtx.agent.confidence ?? 0) * 100)}% confidence`}
                                className="hidden md:flex items-center gap-1.5 text-[10px] bg-muted px-2 py-0.5 rounded text-muted-foreground max-w-xs"
                            >
                                <span className={`h-1.5 w-1.5 rounded-full shrink-0 ${
                                    (trainingCtx.agent.tier || "").toLowerCase() === "autonomous"
                                        ? "bg-green-500"
                                        : (trainingCtx.agent.tier || "").toLowerCase() === "supervised"
                                            ? "bg-orange-500"
                                            : (trainingCtx.agent.tier || "").toLowerCase() === "intern"
                                                ? "bg-amber-400"
                                                : "bg-sky-400"
                                }`} />
                                <span className="truncate font-medium text-foreground">
                                    {trainingCtx.agent.name || "Hire"}
                                </span>
                                <span className="truncate lowercase">
                                    {trainingCtx.agent.domain || "general"}
                                </span>
                                <span className="uppercase font-semibold shrink-0">
                                    {trainingCtx.agent.tier || "student"}
                                </span>
                                <span className="shrink-0">
                                    {Math.round((trainingCtx.agent.confidence ?? 0) * 100)}%
                                </span>
                            </span>
                        )}
                    </div>
                    <div className="ml-auto flex shrink-0 items-center gap-0.5 sm:gap-1">
                        <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => setSideTab("training")}
                            title="Agent training — teach, score, graduate"
                            aria-label="Agent training — teach, score, graduate"
                            data-testid="canvas-training-button"
                        >
                            <GraduationCap className="h-4 w-4" />
                        </Button>
                        <Button variant="ghost" size="sm" onClick={loadCanvas} title="Refresh" aria-label="Refresh">
                            <RefreshCw className="h-4 w-4" />
                        </Button>
                        <Button variant="ghost" size="sm" onClick={loadHistory} title="Version history" aria-label="Version history">
                            <History className="h-4 w-4" />
                        </Button>
                        <Button variant="ghost" size="sm" onClick={handleDelete} title="Delete" aria-label="Delete">
                            <Trash2 className="h-4 w-4 text-red-500" />
                        </Button>
                    </div>
                </div>

                {/* Main content: canvas + side chat. Narrow screens stack the
                    two columns and scroll the page vertically; desktop keeps
                    the side-by-side split with its own internal scrolling. */}
                <div
                    className="flex-1 flex flex-col md:flex-row overflow-y-auto md:overflow-hidden"
                    data-testid="canvas-main-content"
                >
                    {/* Canvas panel (left/center, takes most space) + mini-app harness (bottom) */}
                    <div
                        className="w-full md:w-auto flex-none md:flex-1 min-w-0 flex flex-col md:overflow-y-auto md:[&>*]:shrink-0"
                        data-testid="canvas-workspace"
                    >
                        {/* Step 3 of the journey: load data — refused until a
                            hire is attached (the section disables itself; the
                            backend 409s regardless). */}
                        {canvasData && (
                            <CanvasDataSection
                                canvasId={canvasId as string}
                                hireAttached={canvasAgents.length > 0}
                                provenanceAgent={
                                    trainingCtx?.agent
                                        ? {
                                              id: trainingCtx.agent.id,
                                              name: trainingCtx.agent.name || "the hire",
                                          }
                                        : null
                                }
                                beforeAttach={() => beforeAttachRef.current?.()}
                                onAttached={(agentId) => {
                                    void loadCanvasAgents();
                                    setAttachNonce(n => n + 1);
                                    if (canvasId && feedbackViewerId) {
                                        attachmentRef.current?.(canvasId, feedbackViewerId, agentId);
                                    }
                                }}
                                onLoaded={() => { void loadCanvas(); }}
                            />
                        )}
                        {canvasData && agentsLoaded && (
                            <CanvasCoordinationPanel actorId={feedbackViewerId}
                                canvasId={canvasId as string} agents={canvasAgents} />
                        )}
                        {canvasData && (
                            <CanvasCapabilityPanel
                                canvasId={canvasId as string}
                                onChanged={() => { void loadCanvas(); }}
                            />
                        )}
                        {/* Step 2 nudge: a canvas with no resolvable hire
                            gets the journey CTA instead of a dead end. */}
                        {canvasData && agentsLoaded && canvasAgents.length === 0 && !trainingCtx?.agent && (
                            <div
                                className="mx-3 mt-3 mb-1 rounded-lg border border-dashed p-4 text-center"
                                data-testid="canvas-no-agent-banner"
                            >
                                <Bot className="h-6 w-6 mx-auto mb-2 text-muted-foreground" />
                                <p className="text-sm font-medium mb-1">This canvas has no agent yet</p>
                                <p className="text-xs text-muted-foreground mb-3">
                                    Add an agent to collaborate in chat, load data, and train it on this canvas.
                                </p>
                                <Button
                                    size="sm"
                                    onClick={() => setAttachOpen(true)}
                                    data-testid="banner-add-agent-button"
                                >
                                    <Bot className="h-4 w-4 mr-1" />
                                    Add an agent
                                </Button>
                            </div>
                        )}
                        {canvasData && goalStarterBrief && (
                            <div
                                data-testid="canvas-goal-starter-status"
                                className="mx-3 mt-3 mb-1 rounded-lg border bg-muted/40 px-3 py-2 text-xs"
                            >
                                <div role="status" aria-live="polite">
                                    <p className="font-medium text-foreground">No draft saved yet</p>
                                    <p className="text-muted-foreground">
                                        This is the task brief. Check the activity before retrying.
                                    </p>
                                    {goalStarterBrief !== canvasData?.title && (
                                        <p
                                            data-testid="canvas-goal-starter-brief"
                                            className="mt-1.5 whitespace-pre-wrap text-foreground"
                                        >
                                            {goalStarterBrief}
                                        </p>
                                    )}
                                </div>
                                <Button
                                    variant="outline"
                                    size="sm"
                                    className="mt-2 h-7 text-xs"
                                    onClick={() => setSideTab("journey")}
                                >
                                    View activity
                                </Button>
                            </div>
                        )}
                        <div
                            className="flex-1 overflow-hidden min-h-[420px] shrink-0"
                            data-testid="canvas-editor"
                        >
                            {loading ? (
                                <div className="flex items-center justify-center h-full">
                                    <p className="text-muted-foreground">Loading canvas…</p>
                                </div>
                            ) : canvasData ? (
                                <CanvasPanel
                                    lastMessage={canvasLastMessage}
                                    // Lossless: the page's own chat/canvas
                                    // handler already moved to `onMessage`
                                    // (see handleWsMessage above) because the
                                    // `lastMessage` slot coalesces a frame
                                    // burst. The panel applies canvas frames
                                    // the same way, so a `canvas:update` that
                                    // lands mid-burst — including the newest
                                    // one — is no longer dropped.
                                    onSocketMessage={onMessage}
                                    registerFlushBeforeSend={registerPanelFlush}
                                    attachmentRef={attachmentRef}
                                    beforeAttachRef={beforeAttachRef}
                                    // Only a marker-only goal starter passes
                                    // these: the panel hides its idle "Saved"
                                    // status, withholds an empty Office export,
                                    // and reports the first confirmed draft.
                                    {...(emptyTextStarter ? {
                                        emptyTextStarter: true,
                                        onEmptyStarterSaved: handleEmptyStarterSaved,
                                    } : {})}
                                />
                            ) : (
                                <div className="flex items-center justify-center h-full">
                                    <Card className="max-w-md text-center">
                                        <CardContent className="pt-6">
                                            <p className="text-muted-foreground mb-4">Canvas not found or deleted.</p>
                                            <Link href="/canvas"><Button>Browse Canvases</Button></Link>
                                        </CardContent>
                                    </Card>
                                </div>
                            )}
                        </div>
                        {canvasData && (
                            <MiniAppHarness
                                key={miniAppEditorKey}
                                principal={gradingPrincipal}
                                canvasId={canvasId as string}
                                lastMessage={lastMessage}
                                // Lossless — see the note on CanvasPanel above.
                                onSocketMessage={onMessage}
                                // Logic saves go through PUT /canvas/{id}/logic,
                                // whose R89 governance gate requires an
                                // AUTONOMOUS agent — without an id every
                                // Save/Dev-Run 403s ("No agent provided",
                                // observed live 2026-09-04). Prefer an
                                // attached hire that qualifies; fall back to
                                // the deep-linked agent like AutonomyPanel.
                                agentId={
                                    canvasAgents.find(
                                        (a) => (a.maturity || "").toLowerCase() === "autonomous"
                                    )?.agent_id ||
                                    (router.query.agent_id as string) ||
                                    undefined
                                }
                                // Default base type for new apps: the kind of
                                // canvas the harness is mounted on, so a
                                // sheets/email/… canvas extends its own kind.
                                canvasType={canvasData?.canvas_type}
                            />
                        )}
                    </div>

                    {/* Draggable vertical border (canvas view ↔ side chat):
                        arrow keys / Home / End also resize it, double-click resets.
                        Stacked narrow layouts have no divider to drag. */}
                    <div
                        className="hidden md:flex shrink-0"
                        data-testid="canvas-resizer-container"
                    >
                        <ResizableDivider
                            {...sidePanel.handleProps}
                            isResizing={sidePanel.isResizing}
                            label="Resize canvas chat panel"
                            data-testid="canvas-panel-resizer"
                        />
                    </div>

                    {/* Side panel (right): agent co-editor chat ↔ agent training */}
                    <div
                        className="flex flex-col bg-muted/30 shrink-0 min-h-[420px] md:min-h-0 max-md:!w-full"
                        style={{ width: sidePanel.width }}
                        data-testid="canvas-side-panel"
                    >
                        {/* Panel tabs */}
                        <div className="px-2 pt-1.5 border-b bg-background/50 shrink-0" role="tablist" aria-label="Agent panel">
                            {/* 4-column grid: a flex row of four labelled tabs is wider
                                than the panel at its narrowest — the last tabs were
                                clipped out of view entirely (Journey/Autonomy
                                "missing"). Widen the panel to read them all. */}
                            <div className="grid grid-cols-4 gap-0.5">
                                <button
                                    role="tab"
                                    aria-selected={sideTab === "chat"}
                                    onClick={() => setSideTab("chat")}
                                    className={`px-1 py-1.5 text-[11px] font-medium rounded-t-md border-b-2 flex items-center justify-center gap-1 whitespace-nowrap ${
                                        sideTab === "chat"
                                            ? "border-primary text-foreground"
                                            : "border-transparent text-muted-foreground hover:text-foreground"
                                    }`}
                                    data-testid="canvas-side-tab-chat"
                                >
                                    <MessageSquare className="h-3.5 w-3.5" /> Chat
                                </button>
                                <button
                                    role="tab"
                                    aria-selected={sideTab === "training"}
                                    onClick={() => setSideTab("training")}
                                    className={`px-1 py-1.5 text-[11px] font-medium rounded-t-md border-b-2 flex items-center justify-center gap-1 whitespace-nowrap ${
                                        sideTab === "training"
                                            ? "border-primary text-foreground"
                                            : "border-transparent text-muted-foreground hover:text-foreground"
                                    }`}
                                    data-testid="canvas-side-tab-training"
                                >
                                    <GraduationCap className="h-3.5 w-3.5" /> Training
                                    {playbookDraftCount > 0 && (
                                        <span
                                            className="text-[9px] px-1 rounded-full bg-amber-500 text-white"
                                            data-testid="training-draft-badge"
                                            title={`${playbookDraftCount} playbook draft(s) awaiting review`}
                                        >
                                            {playbookDraftCount}
                                        </span>
                                    )}
                                </button>
                                <button
                                    role="tab"
                                    aria-selected={sideTab === "journey"}
                                    onClick={() => setSideTab("journey")}
                                    className={`px-1 py-1.5 text-[11px] font-medium rounded-t-md border-b-2 flex items-center justify-center gap-1 whitespace-nowrap ${
                                        sideTab === "journey"
                                            ? "border-primary text-foreground"
                                            : "border-transparent text-muted-foreground hover:text-foreground"
                                    }`}
                                    data-testid="canvas-side-tab-journey"
                                >
                                    <History className="h-3.5 w-3.5" /> Journey
                                </button>
                                <button
                                    role="tab"
                                    aria-selected={sideTab === "autonomy"}
                                    onClick={() => setSideTab("autonomy")}
                                    className={`px-1 py-1.5 text-[11px] font-medium rounded-t-md border-b-2 flex items-center justify-center gap-1 whitespace-nowrap ${
                                        sideTab === "autonomy"
                                            ? "border-primary text-foreground"
                                            : "border-transparent text-muted-foreground hover:text-foreground"
                                    }`}
                                    data-testid="canvas-side-tab-autonomy"
                                >
                                    <ShieldCheck className="h-3.5 w-3.5" /> Autonomy
                                </button>
                            </div>
                        </div>

                        {sideTab === "training" ? (
                            <TrainingPanel
                                key={`training-${attachNonce}`}
                                canvasId={canvasId as string}
                                agentIdHint={(router.query.agent_id as string) || undefined}
                                canvasType={canvasData?.canvas_type}
                                onContextLoaded={setTrainingCtx}
                                onPlaybookDraftsChange={setPlaybookDraftCount}
                                onAddAgent={() => setAttachOpen(true)}
                            />
                        ) : sideTab === "journey" ? (
                            <JourneyPanel canvasId={canvasId as string} />
                        ) : sideTab === "autonomy" ? (
                            <AutonomyPanel
                                canvasId={canvasId as string}
                                agentId={
                                    (router.query.agent_id as string) ||
                                    trainingCtx?.agent?.id ||
                                    undefined
                                }
                            />
                        ) : (
                            <>
                        {/* Chat header */}
                        <div className="px-3 py-2 border-b bg-background/50 shrink-0">
                            <div className="flex items-center gap-2">
                                <div className="h-2 w-2 rounded-full bg-green-500" title={isConnected ? "Connected" : "Disconnected"} />
                                <span className="text-sm font-medium">Agent Co-Editor</span>
                            </div>
                            <p className="text-[10px] text-muted-foreground mt-0.5">
                                Chat with the agent while editing this canvas
                            </p>
                        </div>

                        {/* Chat messages */}
                        <div className="flex-1 overflow-y-auto p-3 space-y-3">
                            {messages.length === 0 && historyLoadError && (
                                <div className="flex flex-col items-center gap-2 py-8 text-sm">
                                    <p className="text-destructive">Couldn&apos;t load chat history.</p>
                                    <Button variant="outline" size="sm" className="gap-1.5" onClick={retryChatHistory}>
                                        <RefreshCw className="h-3.5 w-3.5" /> Retry
                                    </Button>
                                </div>
                            )}
                            {messages.length === 0 && !historyLoadError && (
                                <div className="text-center text-muted-foreground text-sm py-8">
                                    <p className="mb-2">💬 Ask the agent to modify this canvas</p>
                                    <p className="text-xs">e.g. &quot;Add a new row to the spreadsheet&quot; or &quot;Change the chart to a bar chart&quot;</p>
                                </div>
                            )}
                            {messages.map(msg => (
                                <div key={msg.id} className={`text-sm ${msg.type === "user" ? "text-right" : ""}`}>
                                    <div className={`inline-block max-w-full px-3 py-2 rounded-lg ${
                                        msg.type === "user"
                                            ? "bg-primary text-primary-foreground"
                                            : msg.type === "system"
                                            ? "bg-amber-100 text-amber-900 dark:bg-amber-900/30 dark:text-amber-200"
                                            : "bg-background border"
                                    }`}>
                                        {msg.type === "assistant"
                                            ? <ChatMarkdown content={msg.content} />
                                            : msg.content}
                                    </div>
                                    {msg.type === "assistant" && !!msg.reasoningTrace?.length && (
                                        <ReasoningChain
                                            steps={msg.reasoningTrace}
                                            agentId={msg.agentId || trainingCtx?.agent?.id}
                                            runId={msg.executionId}
                                            executionId={msg.executionId && msg.executionId !== "live" ? msg.executionId : undefined}
                                        />
                                    )}
                                    {msg.type === "assistant" && (
                                        <>
                                            {!!msg.teaching && (
                                                <TeachingNotice notice={msg.teaching} />
                                            )}
                                            {!!msg.matchedPlaybooks?.length && (
                                                <div className="flex flex-wrap gap-1 mt-1" data-testid="matched-playbooks">
                                                    {msg.matchedPlaybooks.map(pb => (
                                                        <span
                                                            key={pb.id}
                                                            className="text-[10px] px-1.5 py-0.5 rounded bg-violet-100 text-violet-800 dark:bg-violet-900/40 dark:text-violet-300"
                                                            title="An approved company playbook guided this reply"
                                                        >
                                                            📖 {pb.name}
                                                        </span>
                                                    ))}
                                                </div>
                                            )}
                                            <ChatFeedbackControls
                                                selected={msg.feedback ?? null}
                                                disabled={clearFeedbackIntent.blocked || (!!feedbackAgentId && agentFeedbackIntent.blocked)
                                                    || feedbackGestureBusy === trainingFeedbackScope.current}
                                                onFeedback={(type, comment) => handleFeedback(msg, type, comment)}
                                            />
                                        </>
                                    )}
                                </div>
                            ))}
                            {historyRuns.length > 0 && (
                                <div className="pt-1 space-y-2" data-testid="canvas-history-runs">
                                    <p className="text-[10px] uppercase font-bold text-muted-foreground tracking-wider">
                                        Previous run reasoning
                                    </p>
                                    {historyRuns.slice().reverse().map(run => (
                                        <ReasoningChain
                                            key={run.execution_id}
                                            steps={(run.steps || []).map((s: any) => ({
                                                type: s.step_type ?? "step",
                                                thought: s.thought,
                                                action: s.action,
                                                observation: s.observation,
                                                step: s.step_number,
                                            }))}
                                            agentId={run.agent_id || trainingCtx?.agent?.id}
                                            runId={run.execution_id}
                                            executionId={run.execution_id}
                                        />
                                    ))}
                                </div>
                            )}
                            {isAgentResponding && (
                                <div className="text-sm text-muted-foreground">
                                    <span className="animate-pulse">●●● Agent is working…</span>
                                </div>
                            )}
                            <div ref={chatEndRef} />
                        </div>

                        {/* Chat input */}
                        <div className="p-3 border-t shrink-0">
                            {feedbackAgentId && agentFeedbackIntent.notice && <div role="status" className="text-xs pb-2">
                                <p>{agentFeedbackIntent.notice}</p>
                                {agentFeedbackIntent.pending && <Button variant="outline" disabled={agentFeedbackIntent.busy}
                                    onClick={handleRecoverTrainingFeedback}>Check original agent feedback</Button>}
                            </div>}
                            {clearFeedbackIntent.notice && <div role="status" data-testid="canvas-clear-feedback-notice" className="text-xs pb-2">
                                <p>{clearFeedbackIntent.notice}</p>
                                {clearFeedbackIntent.pending && <Button variant="outline" disabled={clearFeedbackIntent.busy}
                                    onClick={handleRecoverFeedbackClear}>Check original feedback clear</Button>}
                            </div>}
                            {feedbackNotice && (
                                <p role="status" data-testid="canvas-feedback-notice" className="text-[10px] text-green-600 dark:text-green-400 pb-1.5">
                                    {feedbackNotice}
                                </p>
                            )}
                            <div className="flex gap-2 items-end">
                                <Textarea
                                    ref={chatInputRef}
                                    rows={1}
                                    value={chatInput}
                                    onChange={(e: any) => setChatInput(e.target.value)}
                                    onKeyDown={(e: any) => e.key === "Enter" && !e.shiftKey && (e.preventDefault(), handleSendMessage())}
                                    placeholder="Ask the agent to edit…"
                                    disabled={isAgentResponding}
                                    className="flex-1 min-h-[44px] max-h-[140px] resize-none px-4 py-2.5 text-base"
                                />
                                <Button size="icon" className="h-11 w-11 shrink-0" onClick={handleSendMessage} disabled={isAgentResponding || !chatInput.trim()} aria-label="Send message">
                                    <Send className="h-5 w-5" />
                                </Button>
                            </div>
                        </div>
                            </>
                        )}
                    </div>
                </div>

                {/* Version history slide-out — shared component, same panel the
                    chat-page host renders (restore works for every canvas app) */}
                {showHistory && (
                    <div
                        className="absolute top-12 bottom-0 w-64 max-md:!w-full bg-background border-l shadow-lg z-40 overflow-y-auto max-md:!right-0"
                        style={{ right: sidePanel.width }}
                        data-testid="canvas-history-panel"
                    >
                        <div className="p-3 border-b flex justify-between items-center">
                            <h3 className="text-sm font-semibold">Version History</h3>
                            <Button
                                variant="ghost"
                                size="sm"
                                aria-label="Close version history"
                                onClick={() => setShowHistory(false)}
                            >
                                <ArrowLeft className="h-3 w-3" />
                            </Button>
                        </div>
                        <CanvasVersionHistory
                            canvasId={canvasId as string}
                            onRestored={() => loadCanvas()}
                        />
                    </div>
                )}

                {/* Step 2 of the journey: attach a hire (picker + guided create) */}
                <AgentAttachModal
                    canvasId={canvasId as string}
                    open={attachOpen}
                    onOpenChange={setAttachOpen}
                    onAttached={handleAgentAttached}
                    beforeAttach={() => beforeAttachRef.current?.()}
                />
            </div>
        </>
    );
}
