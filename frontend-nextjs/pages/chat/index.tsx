import React, { useState, useRef, useCallback, useEffect, useSyncExternalStore } from "react";
import { useRouter } from 'next/router';
import { Button } from "../../components/ui/button";
import { Menu, PanelRightOpen, X } from "lucide-react";
import ChatHistorySidebar from "../../components/chat/ChatHistorySidebar";
import ChatInterface from "../../components/chat/ChatInterface";
import AgentWorkspace from "../../components/chat/AgentWorkspace";

const SESSION_STORAGE_KEY = "atom_chat_session_id";
const AUTO_HIDE_STORAGE_KEY = "atom_workspace_autohide";
const CHAT_LIST_OPEN_STORAGE_KEY = "atom_chat_list_open";
/** How long a settled run stays open before auto-hiding. */
const AUTO_HIDE_DELAY_MS = 8000;

const subscribeToStorageKey = (key: string, onStoreChange: () => void): (() => void) => {
    if (typeof window === "undefined") return () => {};
    const onStorage = (event: StorageEvent) => {
        if (event.key === key) onStoreChange();
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
};
// Storage can be unavailable (SSR, private mode, blocked cookies). Reads fall
// back to the callers' defaults and writes become no-ops so in-memory UI state
// keeps working instead of throwing.
const safeGetStorageItem = (key: string): string | null => {
    if (typeof window === "undefined") return null;
    try {
        return window.localStorage.getItem(key);
    } catch {
        return null;
    }
};
const safeSetStorageItem = (key: string, value: string): void => {
    if (typeof window === "undefined") return;
    try {
        window.localStorage.setItem(key, value);
    } catch {
        // ignore — callers already updated their in-memory state
    }
};
const safeRemoveStorageItem = (key: string): void => {
    if (typeof window === "undefined") return;
    try {
        window.localStorage.removeItem(key);
    } catch {
        // ignore
    }
};
const getSavedSession = () => {
    if (typeof window === "undefined") return null;
    const saved = safeGetStorageItem(SESSION_STORAGE_KEY);
    return saved && saved !== "new" ? saved : null;
};
const getSavedAutoHide = () => {
    if (typeof window === "undefined") return true;
    return safeGetStorageItem(AUTO_HIDE_STORAGE_KEY) !== "off";
};
const getSavedChatListOpen = () => {
    if (typeof window === "undefined") return true;
    return safeGetStorageItem(CHAT_LIST_OPEN_STORAGE_KEY) !== "false";
};
const getServerNull = (): null => null;
const getServerTrue = () => true;

const ChatPage = () => {
    const router = useRouter();
    const { agent_id, goal_run_id } = router.query;
    const initialAgentId = Array.isArray(agent_id) ? agent_id[0] : agent_id || null;
    // Opened from a goal run ("Chat with this agent"): carry the run so a
    // /teach in this chat lands on the goal being worked.
    const initialGoalRunId = Array.isArray(goal_run_id) ? goal_run_id[0] : goal_run_id || null;

    // Restore the last active session after a page reload so the conversation
    // isn't lost (the chat sidebar lists sessions, but the middle pane should
    // resume where the user left off).
    const subscribeToSession = useCallback(
        (onStoreChange: () => void) => subscribeToStorageKey(SESSION_STORAGE_KEY, onStoreChange),
        []
    );
    const restoredSessionId = useSyncExternalStore(
        subscribeToSession,
        getSavedSession,
        getServerNull
    );
    const [sessionOverride, setSessionOverride] = useState<string | null | undefined>(undefined);
    const selectedSessionId = sessionOverride === undefined
        ? restoredSessionId
        : sessionOverride;
    // Bumped whenever the sidebar must re-fetch (delete or durable reply).
    const [historyRefreshKey, setHistoryRefreshKey] = useState(0);
    // Mobile drawer state.
    const [showSidebar, setShowSidebar] = useState(false);
    const [showWorkspace, setShowWorkspace] = useState(false);

    // ── Desktop chat history list collapse ───────────────────────────────
    // Expanded by default and persisted. The sidebar stays mounted (hidden)
    // while collapsed so its fetched list and search query survive toggling;
    // only the pane width changes, so ChatInterface and its draft are never
    // remounted.
    const subscribeToChatList = useCallback(
        (onStoreChange: () => void) => subscribeToStorageKey(CHAT_LIST_OPEN_STORAGE_KEY, onStoreChange),
        []
    );
    const restoredChatListOpen = useSyncExternalStore(
        subscribeToChatList,
        getSavedChatListOpen,
        getServerTrue
    );
    const [chatListOpenOverride, setChatListOpenOverride] = useState<boolean | undefined>(undefined);
    const chatListOpen = chatListOpenOverride ?? restoredChatListOpen;

    const handleToggleChatList = useCallback(() => {
        setChatListOpenOverride((previous) => !(previous ?? restoredChatListOpen));
    }, [restoredChatListOpen]);

    // Persist only user-driven changes (never the restored default), and
    // survive storage being unavailable.
    useEffect(() => {
        if (chatListOpenOverride === undefined) return;
        safeSetStorageItem(CHAT_LIST_OPEN_STORAGE_KEY, chatListOpenOverride ? "true" : "false");
    }, [chatListOpenOverride]);

    // ── Workspace auto-show / auto-hide ──────────────────────────────────
    // The desktop pane stays mounted; `workspaceOpen` only toggles between
    // the full panel and the slim activity rail. Policy: open as soon as
    // agent activity streams in, collapse ~8s after the run settles —
    // unless the user grabbed control (manual close suppresses auto-open
    // for the rest of that run; any interaction cancels the pending hide).
    const [workspaceOpen, setWorkspaceOpen] = useState(true);
    const subscribeToAutoHide = useCallback(
        (onStoreChange: () => void) => subscribeToStorageKey(AUTO_HIDE_STORAGE_KEY, onStoreChange),
        []
    );
    const restoredAutoHide = useSyncExternalStore(
        subscribeToAutoHide,
        getSavedAutoHide,
        getServerTrue
    );
    const [autoHideOverride, setAutoHideOverride] = useState<boolean | undefined>(undefined);
    const autoHideEnabled = autoHideOverride ?? restoredAutoHide;
    const autoOpenedRef = useRef(false);
    const userClosedThisRunRef = useRef(false);
    const settleTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    const cancelSettleTimer = useCallback(() => {
        if (settleTimerRef.current) {
            clearTimeout(settleTimerRef.current);
            settleTimerRef.current = null;
        }
    }, []);

    const handleAgentActivity = useCallback((kind: "step" | "run_start") => {
        if (kind === "run_start") {
            // a fresh run re-arms auto-open even if the user closed the panel
            // during the previous one
            userClosedThisRunRef.current = false;
            cancelSettleTimer();
        }
        setWorkspaceOpen((open) => {
            if (!open && !userClosedThisRunRef.current) {
                autoOpenedRef.current = true;
                return true;
            }
            return open;
        });
    }, [cancelSettleTimer]);

    const handleRunSettled = useCallback(() => {
        if (!autoHideEnabled) return;
        cancelSettleTimer();
        settleTimerRef.current = setTimeout(() => {
            settleTimerRef.current = null;
            if (autoOpenedRef.current) {
                setWorkspaceOpen(false);
                autoOpenedRef.current = false;
            }
        }, AUTO_HIDE_DELAY_MS);
    }, [autoHideEnabled, cancelSettleTimer]);

    const handleToggleWorkspace = useCallback(() => {
        cancelSettleTimer();
        setWorkspaceOpen((open) => {
            const next = !open;
            if (next) {
                autoOpenedRef.current = false;
                userClosedThisRunRef.current = false;
            } else {
                // manual close wins for the rest of the current run
                userClosedThisRunRef.current = true;
                autoOpenedRef.current = false;
            }
            return next;
        });
    }, [cancelSettleTimer]);

    const handleUserInteraction = useCallback(() => {
        cancelSettleTimer();
    }, [cancelSettleTimer]);

    const handleAutoHideToggle = useCallback((enabled: boolean) => {
        setAutoHideOverride(enabled);
        safeSetStorageItem(AUTO_HIDE_STORAGE_KEY, enabled ? "on" : "off");
        if (!enabled) cancelSettleTimer();
    }, [cancelSettleTimer]);

    const handleSessionCreated = useCallback((sessionId: string, meta?: { refreshHistory?: boolean }) => {
        setSessionOverride(sessionId);
        if (sessionId && sessionId !== "new" && sessionId !== "unknown") {
            safeSetStorageItem("atom_chat_session_id", sessionId);
            // A durable reply (including on an existing/auto-created empty
            // session) or a new real session changes the sidebar's title/count.
            // Stream-only adoption explicitly opts out (`refreshHistory:false`).
            if (meta?.refreshHistory !== false) {
                setHistoryRefreshKey((k) => k + 1);
            }
        }
    }, []);

    const handleSelectSession = (id: string) => {
        setSessionOverride(id);
        if (id && id !== "new") {
            safeSetStorageItem("atom_chat_session_id", id);
        }
    };

    // Delete a chat session (shared by the history sidebar and the agent
    // workspace). After a successful delete, drop the persisted session
    // pointer and fall back to a fresh chat if the deleted one was open, then
    // nudge the sidebar to re-fetch its list.
    const handleDeleteSession = useCallback(async (sessionId: string) => {
        if (!sessionId || sessionId === "new" || sessionId === "unknown") return;
        const { apiClient } = await import("../../lib/api-client");
        await apiClient.delete(`/api/chat/sessions/${sessionId}`, {
            timeout: 10000,
            // @ts-ignore
            retry: false,
        });
        if (selectedSessionId === sessionId) {
            safeRemoveStorageItem("atom_chat_session_id");
            setSessionOverride("new");
        }
        setHistoryRefreshKey((k) => k + 1);
    }, [selectedSessionId]);

    // NOTE: ChatInterface is rendered exactly ONCE and shared by both the
    // desktop 3-pane layout and the mobile single-pane layout (the sidebar /
    // workspace are desktop panels or mobile overlay drawers). Rendering a
    // second (CSS-hidden) ChatInterface for mobile used to duplicate every
    // data-testid in the DOM, which broke strict-mode selectors and doubled
    // message counts in E2E tests.
    return (
        <div className="h-full min-h-0 w-full bg-background overflow-hidden rounded-lg border border-border shadow-sm flex flex-col relative">
            {/* Mobile top bar with toggle buttons (hidden on desktop) */}
            <div className="md:hidden flex items-center justify-between p-2 border-b border-border bg-muted/30">
                <Button size="icon" variant="ghost" aria-label="Toggle history" onClick={() => { setShowSidebar(!showSidebar); setShowWorkspace(false); }}>
                    <Menu className="h-4 w-4" />
                </Button>
                <span className="text-sm font-medium">Chat</span>
                <Button size="icon" variant="ghost" aria-label="Toggle workspace" onClick={() => { setShowWorkspace(!showWorkspace); setShowSidebar(false); }}>
                    <PanelRightOpen className="h-4 w-4" />
                </Button>
            </div>

            <div className="flex flex-1 min-h-0 overflow-hidden">
                {/* Left Pane: Chat History (desktop; mobile uses an overlay drawer).
                    Stays mounted when collapsed as a slim 44px rail so the list
                    and search state survive and ChatInterface never remounts. */}
                <div
                    className={`hidden md:block shrink-0 overflow-hidden bg-muted/30 border-r border-border ${chatListOpen ? "w-[15%] min-w-[180px] max-w-[280px]" : "w-11"}`}
                    data-testid="chat-history-pane"
                    data-collapsed={!chatListOpen}
                >
                    <ChatHistorySidebar
                        selectedSessionId={selectedSessionId}
                        onSelectSession={handleSelectSession}
                        onDeleteSession={handleDeleteSession}
                        refreshKey={historyRefreshKey}
                        collapsed={!chatListOpen}
                        onToggleCollapsed={handleToggleChatList}
                    />
                </div>

                {/* Middle Pane: Chat Interface (single instance for all layouts) */}
                <div className="flex-1 min-w-0 min-h-0">
                    <ChatInterface
                        sessionId={selectedSessionId}
                        onSessionCreated={handleSessionCreated}
                        initialAgentId={initialAgentId}
                        initialGoalRunId={initialGoalRunId}
                    />
                </div>

                {/* Right Pane: Agent Workspace (desktop; mobile uses an overlay drawer).
                    Stays mounted while "closed" so it renders as the slim activity rail
                    and keeps receiving WebSocket events for auto-show. */}
                <div className={`hidden md:block ${workspaceOpen ? "w-[45%] min-w-[300px]" : "w-11"} bg-muted/10 border-l border-border shrink-0`}>
                    <AgentWorkspace
                        sessionId={selectedSessionId}
                        initialAgentId={initialAgentId}
                        collapsed={!workspaceOpen}
                        onToggleCollapsed={handleToggleWorkspace}
                        onAgentActivity={handleAgentActivity}
                        onRunSettled={handleRunSettled}
                        onUserInteraction={handleUserInteraction}
                        autoHide={autoHideEnabled}
                        onAutoHideToggle={handleAutoHideToggle}
                        onDeleteSession={handleDeleteSession}
                    />
                </div>
            </div>

            {/* Mobile drawers (only rendered while open) */}
            {showSidebar && (
                <div className="md:hidden absolute inset-y-0 left-0 w-64 bg-background border-r border-border shadow-lg z-10">
                    <div className="flex justify-end p-1">
                        <Button size="icon" variant="ghost" aria-label="Close history" onClick={() => setShowSidebar(false)}>
                            <X className="h-4 w-4" />
                        </Button>
                    </div>
                    <ChatHistorySidebar
                        selectedSessionId={selectedSessionId}
                        onSelectSession={(id) => { handleSelectSession(id); setShowSidebar(false); }}
                        onDeleteSession={handleDeleteSession}
                        refreshKey={historyRefreshKey}
                    />
                </div>
            )}

            {showWorkspace && (
                <div className="md:hidden absolute inset-y-0 right-0 w-64 bg-background border-l border-border shadow-lg z-10">
                    <div className="flex justify-end p-1">
                        <Button size="icon" variant="ghost" aria-label="Close workspace" onClick={() => setShowWorkspace(false)}>
                            <X className="h-4 w-4" />
                        </Button>
                    </div>
                    <AgentWorkspace
                        sessionId={selectedSessionId}
                        initialAgentId={initialAgentId}
                        onDeleteSession={handleDeleteSession}
                    />
                </div>
            )}
        </div>
    );
};

export default ChatPage;
