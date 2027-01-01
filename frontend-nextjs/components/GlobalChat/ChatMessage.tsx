import React, { useState } from 'react';
import Link from 'next/link';
import { cn } from "@/lib/utils";
import { ReasoningChain } from "@/components/Agents/ReasoningChain";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import WorkbookResultCard from "@/components/chat/WorkbookResultCard";
import { ScheduleReview } from "@/components/chat/ScheduleReview";
import ChatMarkdown from "@/components/canvas/ChatMarkdown";
import { TeachingNotice, type TeachingNoticeData } from "@/components/chat/TeachingNotice";
import { AGENT_CHAT } from "@/src/lib/testIds";
import {
    User,
    Bot,
    AlertTriangle,
    Play,
    Calendar,
    Mail,
    Eye,
    CheckCircle,
    XCircle,
    Edit,
    Settings,
    Brain,
    Wrench,
    MessageCircle,
    ThumbsDown,
    ThumbsUp,
    MessageSquare,
    RefreshCw,
    GitFork,
    PanelRight
} from "lucide-react";

export interface ChatAction {
    type: "execute" | "schedule" | "edit" | "confirm" | "cancel" |
    "create_event" | "send_email" | "view_inbox" | "view_calendar" |
    "view_template" | "open_builder";
    label: string;
    workflowId?: string;
    templateId?: string;
    workflowData?: any;
    data?: any;
}

/** One backend-supplied document attached to a turn
 * (metadata.document_sources[]). This is NOT a citation claim: it records a
 * file that was supplied with the answer, not that the model used it. */
export interface DocumentSource {
    resourceId: string;
    fileName: string;
}

export interface ChatMessageData {
    id: string;
    type: "user" | "assistant" | "system" | "error";
    content: string;
    timestamp: Date | string;
    /** Backend failure classification for error-type bubbles (e.g.
     * empty_reply, turn_budget_exceeded) — preserved from the structured
     * response so the UI can offer the right next action. */
    errorCode?: string;
    /** Explicit partial backend outcome for a successful, finalized
     * assistant reply. Omitted for complete, legacy, pending and failed turns. */
    outcome?: "partial";
    /** User-submitted images (data URLs) — rendered on the user bubble and
     * routed to vision-capable models for the turn. */
    images?: string[];
    workflowData?: {
        workflowId?: string;
        workflowName?: string;
        stepsCount?: number;
        isScheduled?: boolean;
        requiresConfirmation?: boolean;
    };
    actions?: ChatAction[];
    reasoningTrace?: ReasoningStep[];
    /** Original server turn identity; never inferred from the message id. */
    agentId?: string;
    executionId?: string;
    /** The model's chain-of-thought for this reply ("what the agent was
     * thinking") — rendered as the reasoning drawer and included in feedback
     * payloads so training captures the thinking, not just the answer. */
    reasoning?: string;
    model?: string;
    provider?: string;
    /** The auto-retrieved memory context injected before this answer
     * (memory-transparency drawer, UI gap #5). */
    memoryContext?: string;
    /** Structured workbook/spreadsheet read (schema workbook-result-1) —
     * rendered as a clean results card; the markdown content stays the
     * authoritative text. */
    workbookResult?: any;
    /** Train-from-chat state for this turn — a `/teach` confirmation or a
     * detected directive awaiting confirmation (backend metadata.teaching). */
    teaching?: TeachingNoticeData;
    /** Backend-supplied documents for this turn. Rendered as a separate
     * "Sources supplied" disclosure; never derived from the answer text. */
    documentSources?: DocumentSource[];
    /** Explicit local schedule request for this turn only. */
    scheduleReviewRequest?: string;
    /** Trusted assistant row UUID linking this review to a persisted schedule. */
    scheduleReviewMessageId?: string;
}

export interface ReasoningStep {
    step: number;
    thought?: string;
    action?: string | { tool: string; params?: any };
    observation?: string;
    final_answer?: string;
    timestamp?: Date | string;
    status?: string;
    [key: string]: any;
}

/** Wrap a raw chain-of-thought string as a thought step so every surface
 * renders it through the same ReasoningChain drawer (WS steps and REST
 * fallback converge on one shape). Returns null for empty input. */
export function reasoningTextToStep(text?: string | null): ReasoningStep | null {
    const t = (text || "").trim();
    if (!t) return null;
    return {
        step: 1, // Display sequence only, never a durable step locator.
        type: "thought",
        metadata: { source_kind: "reasoning_summary" },
        thought: t,
        content: t,
        timestamp: new Date().toISOString(),
    };
}

/** Validate the optional wire shape
 * `metadata.document_sources=[{resource_id, file_name}]`. Malformed entries
 * are ignored, and a missing/non-array payload yields no sources at all, so
 * legacy messages keep rendering exactly as before. */
export function normalizeDocumentSources(raw: unknown): DocumentSource[] {
    if (!Array.isArray(raw)) return [];
    const sources: DocumentSource[] = [];
    const seen = new Set<string>();
    for (const item of raw) {
        if (!item || typeof item !== "object") continue;
        const candidate = item as { resource_id?: unknown; file_name?: unknown };
        if (typeof candidate.resource_id !== "string" || typeof candidate.file_name !== "string") {
            continue;
        }
        const resourceId = candidate.resource_id.trim();
        const fileName = candidate.file_name.trim();
        if (!resourceId || resourceId !== candidate.resource_id || resourceId.length > 200
                || resourceId === "." || resourceId === ".." || !fileName || seen.has(resourceId)) continue;
        seen.add(resourceId);
        sources.push({ resourceId, fileName });
        if (sources.length >= 10) break;
    }
    return sources;
}

interface ChatMessageProps {
    message: ChatMessageData;
    onActionClick: (action: ChatAction) => void;
    onFeedback?: (messageId: string, type: 'thumbs_up' | 'thumbs_down', comment?: string) => void;
    onRegenerate?: (messageId: string) => void;
    /** Fork-from-here: copy the conversation up to this reply into a new
     * session. Only meaningful when the message carries a durable backend
     * id (history-loaded messages), which the parent guards. */
    onFork?: (messageId: string) => void;
    /** Open THIS reply as a co-editable canvas. Deterministic per-message
     * conversion — no "latest draft" heuristic picks another message. */
    onOpenInCanvas?: (message: ChatMessageData) => void;
}

export function ChatMessage({ message, onActionClick, onFeedback, onRegenerate, onFork, onOpenInCanvas }: ChatMessageProps) {
    const isUser = message.type === 'user';
    const [showComment, setShowComment] = useState(false);
    const [comment, setComment] = useState('');

    const getActionIcon = (type: string) => {
        switch (type) {
            case 'execute': return <Play className="h-3 w-3 mr-1" />;
            case 'schedule': return <Calendar className="h-3 w-3 mr-1" />;
            case 'create_event': return <Calendar className="h-3 w-3 mr-1" />;
            case 'view_calendar': return <Calendar className="h-3 w-3 mr-1" />;
            case 'send_email': return <Mail className="h-3 w-3 mr-1" />;
            case 'view_inbox': return <Mail className="h-3 w-3 mr-1" />;
            case 'confirm': return <CheckCircle className="h-3 w-3 mr-1" />;
            case 'cancel': return <XCircle className="h-3 w-3 mr-1" />;
            case 'edit': return <Edit className="h-3 w-3 mr-1" />;
            case 'view_template': return <Eye className="h-3 w-3 mr-1" />;
            case 'open_builder': return <Edit className="h-3 w-3 mr-1" />;
            default: return <Settings className="h-3 w-3 mr-1" />;
        }
    };

    return (
        <>
        {message.type === 'error' ? (
            // Error variant: a distinct amber alert block so the user can tell
            // their run was halted (e.g. budget-exceeded) at a glance, rather
            // than reading a normal assistant bubble. role="alert" makes it
            // accessible and queryable in tests.
            <div className="flex w-full min-w-0 justify-start gap-2 mb-4 group" role="alert" data-testid="chat-error-message">
                <Avatar className="h-8 w-8 shrink-0">
                    <AvatarFallback className="bg-amber-100 text-amber-700 dark:bg-amber-900 dark:text-amber-200">
                        <AlertTriangle className="h-4 w-4" />
                    </AvatarFallback>
                </Avatar>
                <div className="flex flex-col min-w-0 max-w-[80%] items-start">
                    <Card className="max-w-full min-w-0 border-amber-200 bg-amber-50 shadow-sm dark:border-amber-800 dark:bg-amber-950">
                        <CardContent className="p-3 text-sm min-w-0 whitespace-pre-wrap text-amber-900 break-words [overflow-wrap:anywhere] dark:text-amber-100">
                            <Badge variant="outline" className="text-[10px] h-5 mb-2 border-amber-300 text-amber-700 dark:border-amber-700 dark:text-amber-200">
                                Error
                            </Badge>
                            {message.errorCode === 'turn_objective_not_met' ? (
                                <>
                                    <div className="font-bold mb-1">Request incomplete</div>
                                    <div className="mb-2 break-words [overflow-wrap:anywhere]">
                                        Do not rely on this answer yet. Check the source and decision rules, then retry.
                                    </div>
                                    <div className="border-t border-amber-200 pt-2 mt-2 break-words [overflow-wrap:anywhere] dark:border-amber-800">
                                        {message.content}
                                    </div>
                                </>
                            ) : message.errorCode === 'outcome_unconfirmed' ? (
                                <>
                                    <div className="font-bold mb-1">Result unconfirmed</div>
                                    <div className="mb-2 break-words [overflow-wrap:anywhere]">
                                        I could not verify the result. If you requested a change, check the destination before retrying to avoid a duplicate.
                                    </div>
                                    <div className="border-t border-amber-200 pt-2 mt-2 break-words [overflow-wrap:anywhere] dark:border-amber-800">
                                        {message.content}
                                    </div>
                                </>
                            ) : (
                                <div>{message.content}</div>
                            )}
                        </CardContent>
                    </Card>
                </div>
            </div>
        ) : (
        <div
            className={cn("flex w-full min-w-0 gap-2 mb-4 group", isUser ? "justify-end" : "justify-start")}
            data-testid={isUser ? "user-message" : "assistant-message"}
        >
            {!isUser && (
                <Avatar className="h-8 w-8 shrink-0">
                    <AvatarImage src="/bot-avatar.png" />
                    <AvatarFallback className="bg-primary text-primary-foreground"><Bot className="h-4 w-4" /></AvatarFallback>
                </Avatar>
            )}

            <div className={cn("flex flex-col min-w-0 max-w-[80%]", isUser ? "items-end" : "items-start")}>
                <Card
                    className={cn(
                        "border-none shadow-sm max-w-full min-w-0",
                        isUser ? "bg-primary text-primary-foreground" : "bg-muted"
                    )}
                    data-testid={isUser ? undefined : AGENT_CHAT.RESPONSE}
                >
                    <CardContent className={cn("p-3 text-base leading-relaxed min-w-0 break-words [overflow-wrap:anywhere]", isUser && "whitespace-pre-wrap")}>
                        {message.images && message.images.length > 0 && (
                            <div className="flex gap-2 flex-wrap mb-2">
                                {message.images.map((img, i) => (
                                    // eslint-disable-next-line @next/next/no-img-element
                                    <img
                                        key={i}
                                        src={img}
                                        alt={`submitted image ${i + 1}`}
                                        className="max-h-40 rounded-md border border-white/20 object-cover"
                                    />
                                ))}
                            </div>
                        )}
                        {/* Assistant/system replies are markdown (headings, lists,
                            GFM tables) rendered through the shared sanitized
                            pipeline; user bubbles stay plain pre-wrapped text. */}
                        {isUser ? message.content : (
                            <>
                                {message.workbookResult ? (
                                    <WorkbookResultCard
                                        result={message.workbookResult}
                                        rawText={message.content}
                                    />
                                ) : (
                                    <ChatMarkdown content={message.content} readable />
                                )}
                            </>
                        )}

                        {!isUser && message.type === 'assistant' && message.outcome === 'partial' && (
                            <div role="status" aria-label="Partially complete" className="mt-2">
                                <details
                                    className="rounded-md border border-border bg-background px-3 py-2 text-sm text-foreground"
                                    data-testid="partial-outcome"
                                >
                                    <summary className="cursor-pointer select-none text-sm font-medium text-foreground">
                                        Partially complete
                                    </summary>
                                    <p className="mt-1 text-sm leading-relaxed text-foreground">
                                        Atom could not confirm every step. Check the draft or evidence before acting.
                                    </p>
                                </details>
                            </div>
                        )}

                        {message.workflowData && (
                            <div className={cn(
                                "mt-3 p-2 rounded-md text-xs",
                                isUser ? "bg-primary-foreground/10" : "bg-background"
                            )}>
                                <div className="flex items-center gap-2 mb-1">
                                    <Badge variant="outline" className="text-[10px] h-5">
                                        {message.workflowData.stepsCount} steps
                                    </Badge>
                                    {message.workflowData.isScheduled && (
                                        <Badge variant="secondary" className="text-[10px] h-5">
                                            Scheduled
                                        </Badge>
                                    )}
                                </div>
                                <div className="font-medium">{message.workflowData.workflowName}</div>
                            </div>
                        )}

                        {/* Reasoning Trace */}
                        {message.reasoningTrace && message.reasoningTrace.length > 0 && (
                            <ReasoningChain steps={message.reasoningTrace as any} agentId={message.agentId} runId={message.executionId} executionId={message.executionId} />
                        )}

                        {/* Train-from-chat: a `/teach` confirmation, or a
                            detected directive awaiting one-click confirmation.
                            Rendered inside the bubble it belongs to so the
                            lesson is anchored to the turn that taught it. */}
                        {!isUser && message.teaching && (
                            <TeachingNotice notice={message.teaching} />
                        )}

                        {!isUser && message.scheduleReviewRequest && (
                            <ScheduleReview
                                request={message.scheduleReviewRequest}
                                messageId={message.scheduleReviewMessageId}
                            />
                        )}
                    </CardContent>

                    {Array.isArray(message.actions) && message.actions.length > 0 && (
                        <CardFooter className="p-2 pt-0 flex flex-wrap gap-2">
                            {message.actions.map((action, idx) => (
                                <Button
                                    key={idx}
                                    variant={action.type === 'execute' ? "default" : "secondary"}
                                    size="sm"
                                    className="h-7 text-xs px-2"
                                    onClick={() => onActionClick(action)}
                                >
                                    {getActionIcon(action.type)}
                                    {action.label}
                                </Button>
                            ))}
                        </CardFooter>
                    )}
                </Card>

                {/* Sources supplied with this turn. A separate, collapsed
                    disclosure — deliberately not inline citations, so the UI
                    never implies the answer used/cited every listed file. */}
                {message.type === 'assistant' && Array.isArray(message.documentSources) && message.documentSources.length > 0 && (
                    <details className="mt-2 px-1 text-[10px] text-muted-foreground" data-testid="sources-supplied">
                        <summary
                            className="cursor-pointer select-none hover:text-foreground"
                            title="Files supplied with this turn — not necessarily cited in the answer."
                        >
                            Sources supplied ({message.documentSources.length})
                        </summary>
                        <ul className="mt-1 space-y-0.5">
                            {message.documentSources.map((source, idx) => (
                                <li key={`${source.resourceId}-${idx}`}>
                                    <Link
                                        href={`/documents/${encodeURIComponent(source.resourceId)}`}
                                        className="underline underline-offset-2 hover:text-foreground"
                                    >
                                        {source.fileName}
                                    </Link>
                                </li>
                            ))}
                        </ul>
                    </details>
                )}

                <div className="text-[10px] text-muted-foreground mt-1 px-1 flex flex-wrap items-center gap-1.5">
                    <span>
                        {new Date(message.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                    </span>
                    {!isUser && typeof message.model === 'string' && message.model.trim() && (
                        <span
                            className="inline-flex max-w-full items-center rounded-md bg-muted px-1 py-0.5 text-[9px] font-medium text-muted-foreground break-words [overflow-wrap:anywhere]"
                            style={{ overflowWrap: 'anywhere' }}
                            title="Actual answering provider/model"
                        >
                            via {message.provider
                                ? `${message.provider}/${message.model}`
                                : message.model}
                        </span>
                    )}
                    {message.type === 'assistant' &&
                        typeof message.model === 'string' &&
                        message.model.trim() && (
                            <details className="min-w-0 max-w-full">
                                <summary className="cursor-pointer select-none py-1.5 text-xs font-medium text-muted-foreground">
                                    Check answer
                                </summary>
                                <div className="mt-1 max-w-xs space-y-1 text-sm leading-relaxed text-foreground">
                                    <p>
                                        Compare the record ID, version and units with your original input.
                                        Recalculate the totals. If something differs, reply with the corrected
                                        input and ask for a revised answer.
                                    </p>
                                    <p>
                                        See{' '}
                                        <Link
                                            href="/assignments"
                                            prefetch={false}
                                            className="underline underline-offset-2"
                                        >
                                            Assignments
                                        </Link>{' '}
                                        for source-based calculations and correction history.
                                    </p>
                                </div>
                            </details>
                        )}
                </div>

                {/* Memory transparency (UI gap #5): what the agent recalled to
                    answer this turn. Collapsed by default. */}
                {!isUser && message.memoryContext && (
                    <details className="mt-2 px-1 group/memory">
                        <summary className="text-[10px] text-muted-foreground cursor-pointer select-none hover:text-foreground">
                            🧠 Context used ({message.memoryContext.length.toLocaleString()} chars)
                        </summary>
                        <pre className="mt-1 max-h-56 overflow-auto rounded-md bg-muted/60 border p-2 text-[10px] leading-relaxed whitespace-pre-wrap font-mono">
                            {message.memoryContext}
                        </pre>
                    </details>
                )}

                {/* Feedback Controls for Assistant */}
                {!isUser && (onFeedback || onRegenerate || onFork || onOpenInCanvas) && (
                    <div className="flex flex-col mt-2 px-1">
                        <div className="flex items-center gap-2 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
                            {onOpenInCanvas && (
                                <Button
                                    size="icon"
                                    variant="ghost"
                                    className="h-6 w-6"
                                    aria-label="Open in canvas"
                                    title="Open in canvas — edit this reply as a co-editable canvas"
                                    data-testid={AGENT_CHAT.OPEN_IN_CANVAS_BUTTON}
                                    onClick={() => onOpenInCanvas(message)}
                                >
                                    <PanelRight className="h-3 w-3 text-muted-foreground hover:text-sky-500" />
                                </Button>
                            )}
                            {onFork && (
                                <Button
                                    size="icon"
                                    variant="ghost"
                                    className="h-6 w-6"
                                    aria-label="Fork from here"
                                    title="Fork from here — copy the conversation up to this reply into a new chat"
                                    data-testid={AGENT_CHAT.FORK_MESSAGE_BUTTON}
                                    onClick={() => onFork(message.id)}
                                >
                                    <GitFork className="h-3 w-3 text-muted-foreground hover:text-purple-500" />
                                </Button>
                            )}
                            {onFeedback && (
                                <Button size="icon" variant="ghost" className="h-6 w-6" aria-label="Thumbs up" onClick={() => onFeedback(message.id, 'thumbs_up')}>
                                    <ThumbsUp className="h-3 w-3 text-muted-foreground hover:text-green-600" />
                                </Button>
                            )}
                            {onFeedback && (
                                <Button size="icon" variant="ghost" className="h-6 w-6" aria-label="Thumbs down" onClick={() => onFeedback(message.id, 'thumbs_down')}>
                                    <ThumbsDown className="h-3 w-3 text-muted-foreground hover:text-red-600" />
                                </Button>
                            )}
                            {onRegenerate && (
                                <Button size="icon" variant="ghost" className="h-6 w-6" aria-label="Regenerate response" onClick={() => onRegenerate(message.id)} title="Regenerate response">
                                    <RefreshCw className="h-3 w-3 text-muted-foreground hover:text-blue-500" />
                                </Button>
                            )}
                            {onFeedback && (
                                <Button size="icon" variant="ghost" className="h-6 w-6" aria-label="Add comment" onClick={() => setShowComment(!showComment)}>
                                    <MessageSquare className={cn("h-3 w-3 transition-colors", showComment ? "text-blue-500" : "text-muted-foreground hover:text-blue-500")} />
                                </Button>
                            )}
                        </div>

                        {showComment && (
                            <div className="mt-2 bg-background border rounded-md p-2 shadow-sm space-y-2 animate-in fade-in slide-in-from-top-1">
                                <div className="text-[10px] text-muted-foreground italic px-1 line-clamp-2 select-none">
                                    &quot;{message.content}&quot;
                                </div>
                                <Textarea
                                    className="text-xs p-2 min-h-[60px]"
                                    placeholder="What was wrong or how can I improve?"
                                    value={comment}
                                    onChange={(e) => setComment(e.target.value)}
                                />
                                <div className="flex justify-end gap-2">
                                    <Button size="sm" variant="ghost" className="h-6 text-[10px]" onClick={() => { setShowComment(false); setComment(''); }}>
                                        Cancel
                                    </Button>
                                    <Button
                                        size="sm"
                                        className="h-6 text-[10px]"
                                        disabled={!comment.trim()}
                                        onClick={() => {
                                            onFeedback(message.id, 'thumbs_down', comment);
                                            setShowComment(false);
                                            setComment('');
                                        }}
                                    >
                                        Submit
                                    </Button>
                                </div>
                            </div>
                        )}
                    </div>
                )}
            </div>

            {isUser && (
                <Avatar className="h-8 w-8 shrink-0">
                    <AvatarFallback className="bg-muted"><User className="h-4 w-4" /></AvatarFallback>
                </Avatar>
            )}
        </div>
        )}
        </>
    );
}
