'use client';

import React, { useState, useEffect, useRef, useId } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Search, Plus, GitFork, Trash2, PanelLeftOpen, PanelLeftClose } from "lucide-react";
import { cn } from "@/lib/utils";
import { AGENT_CHAT } from "@/src/lib/testIds";
import { getCurrentUserId } from "@/lib/identity";

interface ChatSession {
    id: string;
    title: string;
    date: string;
    preview: string;
    messageCount: number;
}

interface ChatHistorySidebarProps {
    selectedSessionId: string | null;
    onSelectSession: (id: string) => void;
    /** Parent-owned delete (so workspace/sidebar share one code path). */
    onDeleteSession?: (id: string) => Promise<void>;
    /** Bump to re-fetch the list after a sibling (workspace) deletes a chat. */
    refreshKey?: number;
    /** Desktop: render as a slim 44px rail with the list content hidden but mounted. */
    collapsed?: boolean;
    /** Desktop: toggles the rail/expanded state. Omit on mobile to hide the toggle. */
    onToggleCollapsed?: () => void;
}

const ChatHistorySidebar: React.FC<ChatHistorySidebarProps> = ({
    selectedSessionId,
    onSelectSession,
    onDeleteSession,
    refreshKey,
    collapsed = false,
    onToggleCollapsed,
}) => {
    const [history, setHistory] = useState<ChatSession[]>([]);
    const [loading, setLoading] = useState(true);
    const [searchQuery, setSearchQuery] = useState("");
    const [forkingId, setForkingId] = useState<string | null>(null);
    const [deletingId, setDeletingId] = useState<string | null>(null);
    const fetchSeqRef = useRef(0);
    const idPrefix = useId();
    // Keep the controlled-region id CSS-selector safe (useId can contain colons).
    const contentId = `chat-history-content-${idPrefix.replace(/[^a-zA-Z0-9_-]/g, "")}`;
    const toggleLabel = collapsed ? "Expand chat list" : "Collapse chat list";

    useEffect(() => {
        fetchChatHistory();
        return () => {
            // Invalidate an in-flight request when the list refreshes or unmounts.
            fetchSeqRef.current += 1;
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [refreshKey]);

    const fetchChatHistory = async () => {
        const fetchSeq = ++fetchSeqRef.current;
        const requestUserId = getCurrentUserId();
        const isCurrent = () => fetchSeqRef.current === fetchSeq
            && getCurrentUserId() === requestUserId;
        try {
            setLoading(true);
            const { apiClient } = await import('../../lib/api-client');
            if (!isCurrent()) return;
            // Use correct backend endpoint for sessions
            let response: any;
            try {
                response = await apiClient.get(`/api/chat/sessions?user_id=${requestUserId}`, {
                    timeout: 5000,
                    // @ts-ignore
                    retry: false
                });
            } catch (error) {
                if (!isCurrent()) return;
                console.error("Error fetching chat history:", error);
                setHistory([]);
                return;
            }
            if (!isCurrent()) return;
            
            const data = response?.data || { sessions: [] };
            // Backend can return sessions as array OR dict
            let sessionsArray: any[] = [];
            if (data.sessions) {
                if (Array.isArray(data.sessions)) {
                    sessionsArray = data.sessions;
                } else if (typeof data.sessions === 'object') {
                    // Convert dict {session_id: {...}} to array
                    sessionsArray = Object.keys(data.sessions).map(key => ({
                        session_id: key,
                        ...data.sessions[key]
                    }));
                }
            }

            if (sessionsArray.length > 0) {
                // Filter out sessions with ID "new" - it conflicts with the new chat sentinel value
                const validSessions = sessionsArray.filter((s: any) => {
                    const id = s.session_id || s.id;
                    return id && id !== "new";
                });

                const nextHistory = validSessions.map((s: any) => {
                    // Get last message from history array if available
                    const lastHistoryItem = s.history && s.history.length > 0
                        ? s.history[s.history.length - 1]
                        : null;
                    const lastMessage = lastHistoryItem?.message || lastHistoryItem?.response?.message || "";
                    const historyCount = Array.isArray(s.history) ? s.history.length : 0;
                    const messageCount = typeof s.message_count === 'number' && Number.isFinite(s.message_count)
                        ? Math.max(0, s.message_count)
                        : historyCount;

                    // Explicit/custom title wins, then the server-derived display
                    // title (first user prompt), then legacy history fallbacks.
                    const explicitTitle = typeof s.title === 'string' ? s.title.trim() : "";
                    const displayTitle = typeof s.display_title === 'string' ? s.display_title.trim() : "";

                    // Handle different date field names
                    const dateStr = s.last_updated || s.last_active || s.created_at;

                    return {
                        id: s.session_id || s.id,
                        title: explicitTitle
                            || displayTitle
                            || (lastMessage ? lastMessage.substring(0, 40) + "..." : "Untitled Chat"),
                        date: dateStr ? new Date(dateStr).toLocaleDateString() : "Unknown",
                        // The count is rendered as its own legible metadata item,
                        // so the preview only carries the last message (if any).
                        preview: lastMessage ? lastMessage.substring(0, 50) : "",
                        messageCount
                    };
                });
                if (!isCurrent()) return;
                setHistory(nextHistory);
            } else {
                // Empty history is the normal fresh-user case, not an error —
                // logging it via console.error trips the Next.js dev overlay
                // and blocks the whole page in dev.
                if (!isCurrent()) return;
                setHistory([]);
            }
        } catch (error) {
            if (!isCurrent()) return;
            console.error("Error fetching chat history:", error);
            setHistory([]);
        } finally {
            if (isCurrent()) setLoading(false);
        }
    };

    const handleNewChat = () => {
        onSelectSession("new");
    };

    // Fork a session: backend copies the conversation into a fresh session
    // (same user). On success, refresh the list and jump into the fork.
    const handleForkChat = async (e: React.MouseEvent, sessionId: string) => {
        e.stopPropagation(); // don't trigger the row's session select
        if (forkingId) return;
        setForkingId(sessionId);
        try {
            const { apiClient } = await import('../../lib/api-client');
            // Chat-store fork: the sidebar lists sessions from /api/chat/sessions,
            // whose messages persist as SQL rows — the atom-agent fork endpoint
            // reads a different (LanceDB) store and would copy nothing here.
            const response = await apiClient.post(
                `/api/chat/sessions/${sessionId}/fork`,
                {},
                { timeout: 15000 }
            );
            const data = response?.data;
            if (data?.success && data?.session_id) {
                await fetchChatHistory();
                onSelectSession(data.session_id);
            } else {
                console.error("Fork failed:", data?.error || "unknown error");
            }
        } catch (error) {
            console.error("Error forking session:", error);
        } finally {
            setForkingId(null);
        }
    };

    // Delete a session: confirm, DELETE on the backend, drop it from the list.
    // When the page supplies `onDeleteSession` the delete is shared with the
    // workspace (single code path + the list re-fetches via `refreshKey`);
    // without it we fall back to a self-contained delete for standalone use.
    const handleDeleteChat = async (e: React.MouseEvent, sessionId: string) => {
        e.stopPropagation(); // don't trigger the row's session select
        if (deletingId) return;
        if (!window.confirm("Delete this chat? This cannot be undone.")) return;
        setDeletingId(sessionId);
        try {
            if (onDeleteSession) {
                await onDeleteSession(sessionId);
            } else {
                const { apiClient } = await import('../../lib/api-client');
                await apiClient.delete(`/api/chat/sessions/${sessionId}`, {
                    timeout: 10000,
                    // @ts-ignore
                    retry: false
                });
                if (selectedSessionId === sessionId) {
                    onSelectSession("new");
                }
                await fetchChatHistory();
            }
        } catch (error) {
            console.error("Error deleting chat session:", error);
        } finally {
            setDeletingId(null);
        }
    };

    const filteredHistory = history.filter(session =>
        session.title.toLowerCase().includes(searchQuery.toLowerCase()) ||
        session.preview.toLowerCase().includes(searchQuery.toLowerCase())
    );

    return (
        <div
            className={cn(
                "relative flex flex-col h-full w-full min-w-0 max-w-full overflow-hidden",
                // Collapsed: let the page's theme-aware rail background/border
                // show through (works in dark and light themes). Expanded: keep
                // the chat list's existing dark panel treatment.
                collapsed
                    ? "border-r-0 bg-transparent"
                    : "border-r border-slate-800 bg-[#0F172A]"
            )}
        >
            {/* One persistent toggle for both states: the same DOM node swaps
                icon/label/position, so keyboard focus stays on it across toggles. */}
            {onToggleCollapsed && (
                <button
                    type="button"
                    onClick={onToggleCollapsed}
                    aria-label={toggleLabel}
                    title={toggleLabel}
                    aria-expanded={!collapsed}
                    aria-controls={contentId}
                    data-testid="chat-history-toggle"
                    className={cn(
                        "absolute z-10 inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-md transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400 focus-visible:ring-offset-2",
                        collapsed
                            ? "top-2 left-1/2 -translate-x-1/2 text-slate-600 hover:bg-slate-900/10 hover:text-slate-900 focus-visible:ring-offset-background dark:text-slate-300 dark:hover:bg-slate-100/10 dark:hover:text-white"
                            : "top-3 right-3 text-slate-400 hover:bg-slate-800/60 hover:text-slate-100 focus-visible:ring-offset-slate-900"
                    )}
                >
                    {collapsed ? (
                        <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
                    ) : (
                        <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
                    )}
                </button>
            )}

            {/* Controlled content region: stays mounted and hidden while
                collapsed so the fetched list and search input/value survive. */}
            <div
                id={contentId}
                hidden={collapsed}
                data-testid="chat-history-content"
                className={cn(
                    "flex flex-col flex-1 min-h-0 w-full min-w-0 max-w-full",
                    collapsed && "hidden"
                )}
            >
                <div className="w-full min-w-0 max-w-full p-3 border-b border-slate-800 space-y-3">
                    {/* Reserve room for the toggle so New Chat keeps its full
                        label even at the 180px minimum expanded width. */}
                    <div className={cn("w-full min-w-0 max-w-full", onToggleCollapsed && "pr-12")}>
                        <Button
                            className="w-full min-w-0 justify-start gap-1.5 !px-2 h-10 bg-indigo-600 hover:bg-indigo-700"
                            onClick={handleNewChat}
                            data-testid={AGENT_CHAT.HISTORY_BUTTON}
                        >
                            <Plus className="h-4 w-4 shrink-0" />
                            <span className="min-w-0 truncate">New Chat</span>
                        </Button>
                    </div>
                    <div className="relative w-full min-w-0 max-w-full">
                        <Search className="absolute left-2 top-2.5 h-4 w-4 text-slate-500 dark:text-slate-400" />
                        <Input
                            placeholder="Search chats..."
                            className="w-full min-w-0 max-w-full pl-8 bg-slate-900 border-slate-700 text-slate-200"
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                        />
                    </div>
                </div>

                <ScrollArea
                className={cn(
                    "flex-1 w-full min-w-0 max-w-full overflow-hidden",
                    // Radix wraps children in an inline-styled `display: table`
                    // element (`min-width: 100%`) that grows to max-content width.
                    // Force the viewport and its table wrapper to the available
                    // width so long unbroken titles cannot widen history rows.
                    "[&_[data-radix-scroll-area-viewport]]:!w-full [&_[data-radix-scroll-area-viewport]]:!min-w-0 [&_[data-radix-scroll-area-viewport]]:!max-w-full",
                    "[&_[data-radix-scroll-area-viewport]>div]:!block [&_[data-radix-scroll-area-viewport]>div]:!w-full [&_[data-radix-scroll-area-viewport]>div]:!min-w-0 [&_[data-radix-scroll-area-viewport]>div]:!max-w-full"
                )}
            >
                <div className="w-full min-w-0 max-w-full overflow-hidden p-2 space-y-2" data-testid={AGENT_CHAT.HISTORY_LIST}>
                    {loading ? (
                        <div className="p-4 text-center text-slate-500 dark:text-slate-400 text-sm">
                            Loading history...
                        </div>
                    ) : filteredHistory.length === 0 ? (
                        <div className="p-4 text-center text-slate-500 dark:text-slate-400 text-sm">
                            {searchQuery ? "No matches found." : "No chat history."}
                        </div>
                    ) : (
                        filteredHistory.map((session, index) => {
                            const isSelected = selectedSessionId === session.id;
                            const countLabel = `${session.messageCount} ${session.messageCount === 1 ? 'message' : 'messages'}`;
                            const metaId = `${idPrefix}-meta-${index}`;

                            return (
                                <div
                                    key={session.id}
                                    onClick={() => onSelectSession(session.id)}
                                    data-testid={`${AGENT_CHAT.HISTORY_ITEM}-${index}`}
                                    className={cn(
                                        "group flex flex-col gap-1 w-full min-w-0 max-w-full overflow-hidden box-border p-3 rounded-xl cursor-pointer transition-all hover:bg-slate-800/50",
                                        isSelected ? "bg-slate-800 border border-indigo-500/30 shadow-lg shadow-indigo-500/5" : "border border-transparent"
                                    )}
                                >
                                    {/* Selection is a native button (keyboard Enter/Space) and
                                        stays a sibling of the fork/delete buttons so no
                                        interactive controls are ever nested. */}
                                    <button
                                        type="button"
                                        onClick={(e) => {
                                            e.stopPropagation();
                                            onSelectSession(session.id);
                                        }}
                                        aria-current={isSelected ? "true" : undefined}
                                        aria-describedby={metaId}
                                        title={session.title}
                                        className="block w-full min-w-0 max-w-full rounded-md bg-transparent p-0 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
                                    >
                                        <span
                                            title={session.title}
                                            aria-label={session.title}
                                            className={cn(
                                                "block w-full min-w-0 max-w-full whitespace-normal line-clamp-3 [overflow-wrap:anywhere] font-medium text-sm",
                                                isSelected ? 'text-indigo-300' : 'text-slate-200'
                                            )}
                                            style={{
                                                overflowWrap: "anywhere",
                                                display: "-webkit-box",
                                                WebkitBoxOrient: "vertical",
                                                WebkitLineClamp: 3,
                                                overflow: "hidden",
                                            }}
                                        >
                                            {session.title}
                                        </span>
                                    </button>
                                    {session.preview && (
                                        <p title={session.preview} className="w-full min-w-0 max-w-full text-xs text-slate-400 truncate opacity-60">{session.preview}</p>
                                    )}
                                    <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 w-full min-w-0 max-w-full">
                                        <div id={metaId} className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
                                            <span className="whitespace-nowrap text-xs text-slate-400 dark:text-slate-400">{session.date}</span>
                                            <span className="whitespace-nowrap text-xs font-medium text-slate-300">{countLabel}</span>
                                        </div>
                                        <div className="flex items-center gap-1 shrink-0 min-w-fit">
                                            <button
                                                type="button"
                                                onClick={(e) => handleForkChat(e, session.id)}
                                                disabled={forkingId === session.id}
                                                title={forkingId === session.id ? "Forking..." : "Fork this chat (copy the conversation into a new chat)"}
                                                aria-label="Fork this chat"
                                                data-testid={`${AGENT_CHAT.FORK_BUTTON}-${index}`}
                                                className="opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 transition-opacity p-1 rounded-md text-slate-400 hover:text-indigo-300 hover:bg-slate-700/60 disabled:opacity-50 disabled:cursor-wait"
                                            >
                                                <GitFork className="h-3.5 w-3.5" />
                                            </button>
                                            <button
                                                type="button"
                                                onClick={(e) => handleDeleteChat(e, session.id)}
                                                disabled={deletingId === session.id}
                                                title={deletingId === session.id ? "Deleting..." : "Delete this chat"}
                                                aria-label="Delete this chat"
                                                data-testid={`${AGENT_CHAT.DELETE_BUTTON}-${index}`}
                                                className="opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 transition-opacity p-1 rounded-md text-slate-400 hover:text-red-400 hover:bg-slate-700/60 disabled:opacity-50 disabled:cursor-wait"
                                            >
                                                <Trash2 className="h-3.5 w-3.5" />
                                            </button>
                                        </div>
                                    </div>
                                </div>
                            );
                        })
                    )}
                </div>
            </ScrollArea>
            </div>
        </div>
    );
};

export default ChatHistorySidebar;
