'use client';

import React, { useState, useRef, useEffect, useCallback } from "react";
import Link from "next/link";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
    Brain, ListTodo, Globe, AlertTriangle, Trash2, Maximize2, Minimize2,
    ThumbsUp, ThumbsDown, ChevronDown, ChevronRight, Eye, EyeOff, Loader2,
    CircleCheck, CircleX, PanelRightClose, Flag,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { useWebSocket } from "@/hooks/useWebSocket";
import { ArtifactSidebar } from "./ArtifactSidebar";
import { CanvasHost } from "./canvas-host";
import { AssignmentPanel } from "@/components/assignments/AssignmentPanel";
import { useActionProposals } from "@/hooks/useActionProposals";
import {
    fetchSessionTrace, submitStepFeedback, TraceRun,
} from "@/lib/agent-trace-api";

interface AgentStep {
    step: number;
    thought?: string;
    action?: string;
    action_input?: string;
    observation?: string;
    step_type?: string;
    confidence?: number;
    verified?: string;
    verification_evidence?: string;
    duration_ms?: number;
    requested_model?: string;
    resolved_model?: string;
    timestamp?: string;
    execution_id?: string | null;
}

type FeedbackType = "thumbs_up" | "thumbs_down";

/** Live maturity/learning state for one agent (from `maturity_update` frames). */
interface MaturityState {
    agentId: string;
    /** 0..1 confidence score after the latest learning update */
    confidence: number;
    previousConfidence?: number;
    /** maturity tier: student | intern | supervised | autonomous */
    tier?: string;
    previousTier?: string;
    /** true when this update moved the agent across a tier boundary */
    transition?: boolean;
    /** what moved the score: outcome | feedback | correction | training | graduation */
    source?: string;
}

interface AgentRun {
    /** Persisted execution id; "live" is the pseudo-run for legacy payloads. */
    executionId: string;
    agentId?: string;
    status: "running" | "success" | "failed" | "completed" | "unknown";
    steps: AgentStep[];
    startedAt?: string;
    inputSummary?: string;
    fromHistory?: boolean;
    /** step_number -> submitted feedback (optimistic local state) */
    stepFeedback: Record<number, FeedbackType>;
    runFeedback?: FeedbackType | null;
}

interface AgentWorkspaceProps {
    sessionId: string | null;
    initialAgentId?: string | null;
    /** Rail mode: the panel collapses to a slim activity strip (stays mounted). */
    collapsed?: boolean;
    onToggleCollapsed?: () => void;
    /** Fires on any step arrival or run start (auto-show trigger). */
    onAgentActivity?: (kind: "step" | "run_start") => void;
    /** Fires when a run reaches a terminal state (auto-hide trigger). */
    onRunSettled?: () => void;
    /** Fires on clicks inside the panel (cancels the auto-hide timer). */
    onUserInteraction?: () => void;
    /** Auto-hide preference (owned by the page; persisted to localStorage). */
    autoHide?: boolean;
    onAutoHideToggle?: (enabled: boolean) => void;
    /** Delete the current chat session (ChatGPT-style "delete conversation"). */
    onDeleteSession?: (sessionId: string) => void | Promise<void>;
}

function runStatusFromWire(status?: string): AgentRun["status"] {
    switch ((status || "").toLowerCase()) {
        case "running": return "running";
        case "success": return "success";
        case "failed": return "failed";
        case "completed": return "completed";
        default: return "unknown";
    }
}

function runFromHistory(run: TraceRun): AgentRun {
    const stepFeedback: Record<number, FeedbackType> = {};
    run.steps.forEach((s) => {
        if (s.feedback_score === 1) stepFeedback[s.step_number] = "thumbs_up";
        if (s.feedback_score === -1) stepFeedback[s.step_number] = "thumbs_down";
    });
    return {
        executionId: run.execution_id,
        agentId: run.agent_id ?? undefined,
        // backend persists "completed"; treat it as a settled success
        status: runStatusFromWire(
            run.status === "completed" ? "success" : run.status || undefined
        ),
        steps: run.steps.map((s) => ({
            step: s.step_number,
            thought: s.thought ?? undefined,
            action: s.action ?? undefined,
            action_input: s.action_input ?? undefined,
            observation: s.observation ?? undefined,
            step_type: s.step_type ?? undefined,
            confidence: s.confidence ?? undefined,
            verified: s.verified ?? undefined,
            verification_evidence: s.verification_evidence ?? undefined,
            duration_ms: s.duration_ms ?? undefined,
            requested_model: s.requested_model ?? undefined,
            resolved_model: s.resolved_model ?? undefined,
            timestamp: s.timestamp ?? undefined,
        })),
        startedAt: run.started_at ?? undefined,
        inputSummary: run.input_summary ?? undefined,
        fromHistory: true,
        stepFeedback,
        runFeedback: null,
    };
}

function displayAction(action: unknown): string | undefined {
    if (!action) return undefined;
    if (typeof action === "string") return action;
    if (typeof action === "object") {
        const tool = (action as Record<string, unknown>).tool;
        return typeof tool === "string" ? tool : JSON.stringify(action).slice(0, 60);
    }
    return String(action);
}

type ReportState =
    | "idle"
    | "submitting"
    | "recorded"
    | "link_unavailable"
    | "unsupported"
    | "denied"
    | "network";

/**
 * Small inline "Report a problem" form for one persisted reasoning step.
 *
 * The step context is already on screen, so the user is not asked to re-enter
 * the task. Submitting reuses the existing /api/reasoning/feedback write and
 * asks the backend to link it to this exact execution/step. The receipt is
 * shown truthfully: recorded/requested, never applied/verified, and a denied
 * or unsupported subject says so instead of pretending a correction happened.
 */
function StepReportForm({
    run,
    step,
    onCancel,
}: {
    run: AgentRun;
    step: AgentStep;
    onCancel: () => void;
}) {
    const [reason, setReason] = useState("Wrong action taken");
    const [detail, setDetail] = useState("");
    const [state, setState] = useState<ReportState>("idle");
    const [message, setMessage] = useState("");

    const submit = async () => {
        if (run.executionId === "live") {
            setState("unsupported");
            setMessage(
                "This live step is not stored in a durable run yet, so a linked " +
                "correction request cannot be recorded.",
            );
            return;
        }
        setState("submitting");
        setMessage("");
        try {
            const receipt = await submitStepFeedback({
                agentId: run.agentId || "atom_main",
                runId: run.executionId,
                stepIndex: run.steps.findIndex((item) => item.step === step.step),
                stepContent: {
                    source: "agent_workspace",
                    step: step.step,
                    thought: step.thought,
                    action: step.action,
                    observation: step.observation,
                },
                feedbackType: "thumbs_down",
                comment: detail.trim() ? `${reason}: ${detail.trim()}` : reason,
                executionId: run.executionId,
                stepNumber: step.step,
                correctionRequested: true,
                subjectStepNumber: step.step,
                correctionReason: reason,
            });
            if (receipt?.correction_status === "feedback_recorded_audit_unavailable") {
                setState("link_unavailable");
                setMessage(
                    "Feedback was saved, but the audit link could not be recorded. " +
                    "Nothing was applied or verified.",
                );
            } else {
                setState("recorded");
                setMessage(
                    receipt?.correction_status === "already_recorded"
                        ? "This correction request was already recorded. Nothing was applied or verified."
                        : "Correction request recorded and linked to this step. Nothing was applied or verified.",
                );
            }
        } catch (err: any) {
            const status = err?.response?.status;
            if (status === 401 || status === 403) {
                setState("denied");
                setMessage("You do not have authority to record a correction for this step.");
            } else if (status === 404) {
                setState("unsupported");
                setMessage(
                    "This step's run is not in your authorized audit scope, so no " +
                    "request was recorded.",
                );
            } else if (status === 422) {
                setState("unsupported");
                setMessage(
                    err?.response?.data?.detail?.error?.message ||
                        err?.response?.data?.detail?.message ||
                        "This step has no supported correction subject.",
                );
            } else {
                setState("network");
                setMessage("Could not reach the audit service; nothing was recorded.");
            }
        }
    };

    const subject = [
        `Step ${step.step}`,
        displayAction(step.action),
    ].filter(Boolean).join(" · ");

    return (
        <div
            className="mt-2 rounded-md border border-slate-700 bg-slate-900/60 p-2 space-y-2"
            data-testid="step-report-form"
        >
            <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                    <p className="text-xs font-medium text-slate-200">Report a problem</p>
                    <p
                        className="truncate text-[10px] text-slate-500"
                        title={step.observation || subject}
                        data-testid="step-report-subject"
                    >
                        {subject}
                        {step.observation ? ` — ${step.observation.slice(0, 80)}` : ""}
                    </p>
                </div>
                <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-[10px] text-slate-400"
                    onClick={onCancel}
                    data-testid="step-report-cancel"
                >
                    Cancel
                </Button>
            </div>

            {state === "idle" || state === "submitting" ? (
                <>
                    <select
                        aria-label="Reason for reporting this step"
                        className="w-full h-7 text-xs bg-slate-800 border border-slate-700 rounded px-2 text-slate-200"
                        value={reason}
                        onChange={(e) => setReason(e.target.value)}
                        data-testid="step-report-reason"
                    >
                        <option>Wrong result</option>
                        <option>Wrong action taken</option>
                        <option>Missing or wrong evidence</option>
                        <option>Other</option>
                    </select>
                    <input
                        aria-label="Correction detail (optional)"
                        className="w-full h-7 text-xs bg-slate-800 border border-slate-700 rounded px-2 text-slate-200"
                        placeholder="Optional detail — no need to re-enter the task"
                        value={detail}
                        onChange={(e) => setDetail(e.target.value)}
                        data-testid="step-report-detail"
                    />
                    <div className="flex items-center gap-2">
                        <Button
                            variant="ghost"
                            size="sm"
                            className="h-7 px-2 text-xs text-slate-200"
                            onClick={submit}
                            disabled={state === "submitting"}
                            data-testid="step-report-submit"
                        >
                            {state === "submitting" && (
                                <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                            )}
                            Record request
                        </Button>
                        <span className="text-[10px] text-slate-500">
                            Request only — nothing is applied or verified.
                        </span>
                    </div>
                </>
            ) : (
                <div data-testid="step-report-result">
                    <p
                        className={`text-xs ${
                            state === "recorded"
                                ? "text-green-400"
                                : state === "link_unavailable"
                                    ? "text-amber-400"
                                    : "text-red-400"
                        }`}
                    >
                        {message}
                    </p>
                </div>
            )}
        </div>
    );
}

const AgentWorkspace: React.FC<AgentWorkspaceProps> = ({
    sessionId,
    initialAgentId,
    collapsed = false,
    onToggleCollapsed,
    onAgentActivity,
    onRunSettled,
    onUserInteraction,
    autoHide,
    onAutoHideToggle,
    onDeleteSession,
}) => {
    const [runs, setRuns] = useState<AgentRun[]>([]);
    const [agentStatus, setAgentStatus] = useState<string>("idle");
    const [activeAgentSelection, setActiveAgentSelection] = useState({
        sourceAgentId: initialAgentId || null,
        agentId: initialAgentId || null,
    });
    const setActiveAgentId = useCallback((agentId: string | null) => {
        setActiveAgentSelection((prev) => ({ ...prev, agentId }));
    }, []);
    if ((initialAgentId || null) !== activeAgentSelection.sourceAgentId) {
        setActiveAgentSelection({
            sourceAgentId: initialAgentId || null,
            agentId: initialAgentId || activeAgentSelection.agentId,
        });
    }
    const activeAgentId = activeAgentSelection.agentId;
    // Per-agent learning state pushed by the backend (confidence drips,
    // feedback adjudication, training boosts, promotions) in real time.
    const [maturityByAgent, setMaturityByAgent] = useState<Record<string, MaturityState>>({});
    const [activeTab, setActiveTab] = useState<string>("tasks");
    const [isMaximized, setIsMaximized] = useState(false);
    const [unreadState, setUnreadState] = useState({ collapsed, count: 0 });
    if (unreadState.collapsed !== collapsed) {
        setUnreadState({ collapsed, count: 0 });
    }
    const unreadCount = unreadState.collapsed ? unreadState.count : 0;
    const [expandedHistory, setExpandedHistory] = useState<Set<string>>(new Set());
    const [reportTarget, setReportTarget] = useState<{ runId: string; stepNumber: number } | null>(
        null,
    );
    const [traceLoading, setTraceLoading] = useState(false);
    // Whether a canvas is showing in the Artifacts tab — when none is, the
    // artifact list reclaims the host's space instead of floating under a
    // blank two-thirds pane.
    const [canvasOpen, setCanvasOpen] = useState(false);
    const handleCanvasVisibility = useCallback((visible: boolean) => setCanvasOpen(visible), []);
    const scrollRef = useRef<HTMLDivElement>(null);

    // Subscribe to workspace events.
    //
    // DELIVERY: the trace is built from the socket's `onMessage` listener, not
    // from the `lastMessage` state slot. That slot is ONE slot — a burst of
    // workspace frames inside one render commit produces one commit, so an
    // effect keyed on it processes only the newest frame and silently drops the
    // rest. A run's steps arrive as a burst, so that is exactly the frame class
    // this panel exists to show: the trace was rendered with holes in it. The
    // listener fires for every frame, in arrival order.
    const { lastMessage, isConnected, onMessage } = useWebSocket({
        initialChannels: ["workspace:default"]
    });

    // ── Trace history restore ────────────────────────────────────────────
    // Load persisted runs for the session so the trace survives reloads;
    // live events merge into the same run keyed by execution id.
    useEffect(() => {
        let cancelled = false;
        const loadTrace = () => {
            if (!sessionId || sessionId === "new" || sessionId === "unknown") {
                setRuns([]);
                return;
            }
            setTraceLoading(true);
            fetchSessionTrace(sessionId)
                .then((res) => {
                    if (cancelled) return;
                    const history = res.runs.map(runFromHistory);
                    setRuns((prev) => {
                        const live = prev.filter(
                            (r) => !history.some((h) => h.executionId === r.executionId)
                        );
                        return [...history, ...live];
                    });
                })
                .catch(() => {
                    // history restore is best-effort; live events still work
                })
                .finally(() => {
                    if (!cancelled) setTraceLoading(false);
                });
        };
        void loadTrace();
        return () => {
            cancelled = true;
        };
    }, [sessionId]);

    // ── Event ingestion ──────────────────────────────────────────────────
    const processedMessageRef = useRef<any>(null);
    useEffect(() => {
        const processMessage = (lastMessage: any) => {
        if (!lastMessage) return;
        // process each message exactly once even when the effect re-runs
        // because of collapsed/callback/session identity changes
        if (processedMessageRef.current === lastMessage) return;
        processedMessageRef.current = lastMessage;

        if (lastMessage.type === "agent_step_update") {
            // Handle various payload shapes (flat or nested in data):
            //   {step: {...}}                     — flat step object
            //   {data: {step: {...}}}             — step object nested in data
            //   {data: {step: 1, thought: "..."}} — data IS the step object
            let payload: any = lastMessage.data ?? lastMessage;
            let newStep: any = null;
            if (payload.step && typeof payload.step === "object") {
                newStep = payload.step;
            } else if (
                payload &&
                typeof payload === "object" &&
                typeof payload.step === "number"
            ) {
                newStep = payload;
            }
            if (!newStep) return;

            // The live emitters disagree on keys (`output` vs `observation`);
            // normalize here so every consumer can rely on `observation`.
            if (newStep.observation === undefined || newStep.observation === null) {
                newStep = { ...newStep, observation: newStep.output ?? "" };
            }

            // Drop events that belong to a different chat session
            const evtSession = payload.session_id ?? newStep.session_id;
            if (evtSession && sessionId && evtSession !== sessionId) return;

            const executionId: string =
                payload.execution_id ?? newStep.execution_id ?? "live";
            const step: AgentStep = {
                ...newStep,
                execution_id: newStep.execution_id ?? executionId,
            };
            const wireAgentId = payload.agent_id ?? lastMessage.agent_id;

            setRuns((prev) => {
                const current = prev[prev.length - 1];
                // No matching current run → start one. For legacy payloads
                // (no execution id) a step 1 also resets, preserving the
                // old fresh-run behavior.
                if (
                    !current ||
                    current.executionId !== executionId ||
                    (step.step === 1 && current.executionId === "live")
                ) {
                    return [
                        ...prev,
                        {
                            executionId,
                            agentId: wireAgentId ?? undefined,
                            status: "running" as const,
                            steps: [step],
                            stepFeedback: {},
                        },
                    ];
                }
                if (current.steps.some((s) => s.step === step.step)) {
                    // same step number within the run → replace (progressive update)
                    return [
                        ...prev.slice(0, -1),
                        {
                            ...current,
                            steps: current.steps.map((s) =>
                                s.step === step.step ? step : s
                            ),
                        },
                    ];
                }
                return [
                    ...prev.slice(0, -1),
                    { ...current, steps: [...current.steps, step] },
                ];
            });
            setAgentStatus("running");
            if (collapsed) setUnreadState((prev) => ({ ...prev, count: prev.count + 1 }));
            if (wireAgentId) setActiveAgentId(wireAgentId);
            onAgentActivity?.(step.step === 1 ? "run_start" : "step");
        } else if (lastMessage.type === "maturity_update") {
            // Live learning signal: the backend pushes one frame per
            // confidence/tier change so the user watches the agent evolve
            // turn-by-turn instead of polling a stale snapshot.
            const payload = lastMessage.data ?? lastMessage;
            const agentId = payload.agent_id ?? payload.agentId;
            if (agentId && typeof payload.confidence === "number") {
                setMaturityByAgent((prev) => ({
                    ...prev,
                    [agentId]: {
                        agentId,
                        confidence: payload.confidence,
                        previousConfidence:
                            typeof payload.previous_confidence === "number"
                                ? payload.previous_confidence
                                : prev[agentId]?.confidence,
                        tier: payload.tier ?? prev[agentId]?.tier,
                        previousTier: payload.previous_tier ?? prev[agentId]?.tier,
                        transition: Boolean(payload.transition),
                        source: payload.source,
                    },
                }));
            }
        } else if (lastMessage.type === "agent_status_change") {
            // Handle flat or nested status
            const payload = lastMessage.data ?? lastMessage;
            const status = payload.status || "unknown";
            const evtSession = payload.session_id ?? lastMessage.session_id;
            if (!(evtSession && sessionId && evtSession !== sessionId)) {
                setAgentStatus(status);
                const agentId = payload.agent_id ?? lastMessage.agent_id;
                if (agentId) setActiveAgentId(agentId);

                const executionId: string = payload.execution_id ?? "live";
                const runStatus = runStatusFromWire(status);

                setRuns((prev) => {
                    const current = prev[prev.length - 1];
                    if (current && current.executionId === executionId) {
                        return [
                            ...prev.slice(0, -1),
                            { ...current, status: runStatus },
                        ];
                    }
                    // run started before its first step arrived
                    return [
                        ...prev,
                        {
                            executionId,
                            agentId: agentId ?? undefined,
                            status: runStatus,
                            steps: [],
                            stepFeedback: {},
                        },
                    ];
                });

                if (status === "running") {
                    onAgentActivity?.("run_start");
                } else if (runStatus === "success" || runStatus === "failed" || runStatus === "completed") {
                    onRunSettled?.();
                }
            }
        }

        // Auto-switch to artifacts tab when a canvas presentation occurs
        if (lastMessage.type === "canvas:update" || lastMessage.type === "canvas:present") {
            if (lastMessage.data?.action !== "close") {
                setActiveTab("artifacts");
            }
        }
        };
        return onMessage(processMessage);
    }, [onMessage, sessionId, collapsed, onAgentActivity, onRunSettled]);

    // Auto-scroll to bottom of steps
    useEffect(() => {
        if (scrollRef.current) {
            scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
        }
    }, [runs]);

    const currentRun = runs.length > 0 ? runs[runs.length - 1] : null;
    const historyRuns = runs.slice(0, -1);
    const totalSteps = currentRun?.steps.length ?? 0;
    const maturity = activeAgentId ? maturityByAgent[activeAgentId] : undefined;

    const actionProposalsQuery = useActionProposals({
        agentId: activeAgentId,
        statusFilter: "pending_approval",
        limit: 10,
        enabled: Boolean(activeAgentId),
    });
    const pendingProposalCount = actionProposalsQuery.pendingCount;

    const handleClear = () => {
        setRuns([]);
        setAgentStatus("idle");
        setActiveAgentId(null);
    };

    // The workspace trash deletes the whole chat (ChatGPT-style) when it is
    // scoped to a real session; otherwise it just clears the local run steps.
    const handleDelete = async () => {
        onUserInteraction?.();
        if (sessionId && sessionId !== "new" && onDeleteSession) {
            if (!window.confirm("Delete this chat? This cannot be undone.")) return;
            try {
                await onDeleteSession(sessionId);
            } catch (error) {
                console.error("Error deleting chat session:", error);
            }
            return;
        }
        handleClear();
    };

    // ── Feedback (understanding → training loop) ─────────────────────────
    const sendFeedback = useCallback(
        async (run: AgentRun, opts: {
            step?: AgentStep;
            type: FeedbackType;
            comment?: string;
        }) => {
            // Only persisted runs carry an execution id for the DB write-through;
            // legacy "live" runs fall back to governance-only feedback.
            const executionId = run.executionId === "live" ? undefined : run.executionId;
            try {
                await submitStepFeedback({
                    agentId: run.agentId || activeAgentId || "atom_main",
                    runId: run.executionId,
                    stepIndex: opts.step
                        ? run.steps.findIndex((s) => s.step === opts.step!.step)
                        : -1,
                    stepContent: opts.step
                        ? {
                              step: opts.step.step,
                              thought: opts.step.thought,
                              action: opts.step.action,
                              observation: opts.step.observation,
                          }
                        : { input_summary: run.inputSummary ?? "" },
                    feedbackType: opts.type,
                    comment: opts.comment,
                    executionId,
                    stepNumber: opts.step ? opts.step.step : undefined,
                });
            } catch {
                // feedback is best-effort; UI state stays optimistic
            }
        },
        [activeAgentId]
    );

    const handleStepFeedback = (run: AgentRun, step: AgentStep, type: FeedbackType) => {
        onUserInteraction?.();
        const prev = run.stepFeedback[step.step];
        const next = prev === type ? undefined : type;
        setRuns((all) =>
            all.map((r) => {
                if (r.executionId !== run.executionId) return r;
                const stepFeedback = { ...r.stepFeedback };
                if (next) stepFeedback[step.step] = next;
                else delete stepFeedback[step.step];
                return { ...r, stepFeedback };
            })
        );
        if (next) sendFeedback(run, { step, type: next });
    };

    const handleRunFeedback = (run: AgentRun, type: FeedbackType) => {
        onUserInteraction?.();
        const next = run.runFeedback === type ? null : type;
        setRuns((all) =>
            all.map((r) =>
                r.executionId === run.executionId ? { ...r, runFeedback: next } : r
            )
        );
        if (next) sendFeedback(run, { type: next });
    };

    const toggleHistory = (executionId: string) => {
        setExpandedHistory((prev) => {
            const next = new Set(prev);
            if (next.has(executionId)) next.delete(executionId);
            else next.add(executionId);
            return next;
        });
    };

    // ── Rail mode (collapsed) ────────────────────────────────────────────
    if (collapsed && !isMaximized) {
        const isRunning = agentStatus === "running";
        return (
            <div
                className="h-full w-11 flex flex-col items-center gap-3 border-l border-slate-800 bg-[#0F172A] py-3"
                data-testid="workspace-rail"
            >
                <button
                    type="button"
                    aria-label="Expand agent workspace"
                    title="Show agent workspace"
                    className="relative p-1.5 rounded-md text-indigo-400 hover:bg-slate-800"
                    onClick={() => {
                        onUserInteraction?.();
                        onToggleCollapsed?.();
                    }}
                >
                    <Brain className="h-4 w-4" />
                    {isRunning && (
                        <span className="absolute -top-0.5 -right-0.5 h-2 w-2 rounded-full bg-green-400 animate-pulse" />
                    )}
                    {unreadCount > 0 && (
                        <span
                            aria-label={`${unreadCount} unread steps`}
                            className="absolute -bottom-1 -right-1 min-w-[14px] h-[14px] px-0.5 rounded-full bg-indigo-600 text-white text-[9px] font-bold flex items-center justify-center"
                        >
                            {unreadCount > 9 ? "9+" : unreadCount}
                        </span>
                    )}
                </button>
                {totalSteps > 0 && (
                    <span
                        className="text-[10px] text-slate-500 font-mono"
                        title={`${totalSteps} steps in current run`}
                    >
                        {totalSteps}
                    </span>
                )}
            </div>
        );
    }

    // ── Step cards + run headers ─────────────────────────────────────────
    const renderStepFeedback = (run: AgentRun, step: AgentStep) => {
        const selected = run.stepFeedback[step.step];
        const reportOpen =
            reportTarget?.runId === run.executionId &&
            reportTarget?.stepNumber === step.step;
        return (
            <div className="flex items-center gap-1 mt-2 flex-wrap">
                <Button
                    variant="ghost"
                    size="sm"
                    aria-label="Thumbs up"
                    title="Good step — helps training"
                    className={`h-6 w-6 p-0 ${selected === "thumbs_up" ? "text-green-400" : "text-slate-500 hover:text-slate-300"}`}
                    onClick={() => handleStepFeedback(run, step, "thumbs_up")}
                >
                    <ThumbsUp className="h-3 w-3" />
                </Button>
                <Button
                    variant="ghost"
                    size="sm"
                    aria-label="Thumbs down"
                    title="Bad step — helps training"
                    className={`h-6 w-6 p-0 ${selected === "thumbs_down" ? "text-red-400" : "text-slate-500 hover:text-slate-300"}`}
                    onClick={() => handleStepFeedback(run, step, "thumbs_down")}
                >
                    <ThumbsDown className="h-3 w-3" />
                </Button>
                <Button
                    variant="ghost"
                    size="sm"
                    aria-label="Report a problem"
                    title="Report a problem with this step"
                    aria-expanded={reportOpen}
                    className={`h-6 px-2 text-[10px] ${reportOpen ? "text-amber-400" : "text-slate-500 hover:text-slate-300"}`}
                    onClick={() => {
                        onUserInteraction?.();
                        setReportTarget((prev) =>
                            prev?.runId === run.executionId && prev?.stepNumber === step.step
                                ? null
                                : { runId: run.executionId, stepNumber: step.step },
                        );
                    }}
                >
                    <Flag className="h-3 w-3" />
                </Button>
            </div>
        );
    };

    // Backend step events carry `action` as a structured object
    // ({tool, params}) and `action_input` as the params OBJECT — rendering
    // either directly throws "Objects are not valid as a React child".
    // Derive display strings defensively at render time.
    const actionLabel = (action: unknown): string | undefined => {
        if (!action) return undefined;
        if (typeof action === "string") return action;
        if (typeof action === "object") {
            const tool = (action as Record<string, unknown>).tool;
            return typeof tool === "string" ? tool : JSON.stringify(action).slice(0, 60);
        }
        return String(action);
    };
    const inputLabel = (value: unknown): string | undefined => {
        if (value === undefined || value === null || value === "") return undefined;
        if (typeof value === "string") return value;
        try {
            return JSON.stringify(value).slice(0, 120);
        } catch {
            return String(value);
        }
    };

    const renderStepCard = (run: AgentRun, step: AgentStep) => {
        const reportOpen =
            reportTarget?.runId === run.executionId &&
            reportTarget?.stepNumber === step.step;
        return (
        <div key={`${run.executionId}-${step.step}`} className="p-3 rounded-lg bg-slate-800/50 border border-slate-700">
            <div className="flex items-center gap-2 mb-2 flex-wrap">
                <Badge variant="outline" className="text-indigo-400 border-indigo-400">Step {step.step}</Badge>
                {actionLabel(step.action) && <Badge variant="secondary" className="bg-indigo-600 text-white">{actionLabel(step.action)}</Badge>}
                {step.step_type && (
                    <Badge variant="outline" className="text-slate-400 border-slate-600 text-[10px]">{step.step_type}</Badge>
                )}
                {step.verified === "verified" && (
                    <Badge
                        variant="outline"
                        className="text-green-400 border-green-400 text-[10px]"
                        title="Step-level oracle verification with recorded evidence"
                        data-testid="step-verified"
                    >
                        verified (oracle)
                    </Badge>
                )}
                {step.verified === "failed_verification" && (
                    <Badge
                        variant="outline"
                        className="text-red-400 border-red-400 text-[10px]"
                        data-testid="step-failed-verification"
                    >
                        failed verification
                    </Badge>
                )}
                {step.verified === "unverified" && (
                    <Badge
                        variant="outline"
                        className="text-amber-400 border-amber-500/60 text-[10px]"
                        title="The tool self-reported success without independent evidence"
                        data-testid="step-unverified"
                    >
                        unverified
                    </Badge>
                )}
                {!step.verified && (
                    <Badge
                        variant="outline"
                        className="text-slate-500 border-slate-600 text-[10px]"
                        title="No verification state was recorded for this step"
                        data-testid="step-verification-unknown"
                    >
                        verification unknown
                    </Badge>
                )}
                {typeof step.confidence === "number" && (
                    <span className="ml-auto flex items-center gap-1 text-[10px] text-slate-500">
                        confidence
                        <span className="inline-block w-12 h-1 rounded bg-slate-700 overflow-hidden">
                            <span
                                className="block h-full bg-indigo-500"
                                style={{ width: `${Math.round(Math.min(1, Math.max(0, step.confidence)) * 100)}%` }}
                            />
                        </span>
                        {Math.round(step.confidence * 100)}%
                    </span>
                )}
            </div>
            {step.thought && (
                <p className="text-sm text-slate-300 mb-1"><strong>Thinking:</strong> {step.thought}</p>
            )}
            {inputLabel(step.action_input) && (
                <p className="text-xs text-slate-500 font-mono mb-1 truncate" title={inputLabel(step.action_input)}>
                    input: {inputLabel(step.action_input)}
                </p>
            )}
            {step.observation && (
                <p className="text-sm text-slate-400"><strong>Result:</strong> {step.observation}</p>
            )}
            {step.verification_evidence && (
                <details className="mt-1 text-[10px] text-slate-500" data-testid="step-verification-evidence">
                    <summary className="cursor-pointer select-none">Evidence</summary>
                    <p className="mt-1 whitespace-pre-wrap break-words text-slate-400">
                        {step.verification_evidence}
                    </p>
                </details>
            )}
            <div className="flex items-center justify-between flex-wrap gap-1">
                <div className="flex items-center gap-2 text-[10px] text-slate-600">
                    {typeof step.duration_ms === "number" && step.duration_ms > 0 && (
                        <span>{(step.duration_ms / 1000).toFixed(1)}s</span>
                    )}
                    {step.resolved_model && <span>{step.resolved_model}</span>}
                </div>
                {renderStepFeedback(run, step)}
            </div>
            {reportOpen && (
                <StepReportForm
                    run={run}
                    step={step}
                    onCancel={() => setReportTarget(null)}
                />
            )}
        </div>
        );
    };

    const renderRunMeta = (run: AgentRun) => (
        <div className="flex items-center gap-2 flex-wrap">
            {run.status === "running" && <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-400" />}
            {(run.status === "success" || run.status === "completed") && <CircleCheck className="h-3.5 w-3.5 text-green-400" />}
            {run.status === "failed" && <CircleX className="h-3.5 w-3.5 text-red-400" />}
            <span className="text-xs text-slate-300 font-medium">
                {run.executionId === "live" ? "Current run" : run.executionId.slice(0, 8)}
            </span>
            {run.agentId && (
                <Badge variant="outline" className="text-[10px] text-slate-400 border-slate-600">{run.agentId}</Badge>
            )}
            {run.inputSummary && (
                <span className="text-[10px] text-slate-500 truncate max-w-[220px]" title={run.inputSummary}>
                    {run.inputSummary}
                </span>
            )}
        </div>
    );

    return (
        <div
            className={`h-full flex flex-col border-l border-slate-800 bg-[#0F172A] transition-all duration-300 ${isMaximized ? 'fixed inset-0 z-[60] bg-[#020617]' : 'relative overflow-hidden'}`}
            onClick={() => onUserInteraction?.()}
        >
            <div className="p-4 border-b border-slate-800 flex items-center justify-between">
                <h2 className="font-semibold flex items-center gap-2 text-slate-100">
                    <Brain className="h-4 w-4 text-indigo-400" />
                    Agent Workspace
                    {isConnected && <Badge variant="outline" className="text-green-400 border-green-400 text-[10px]">Live</Badge>}
                </h2>
                <div className="flex items-center gap-2">
                    {onToggleCollapsed && (
                        <Button
                            variant="ghost"
                            size="icon"
                            aria-label="Collapse workspace"
                            title="Collapse to the activity rail"
                            className="h-8 w-8 text-slate-500 hover:text-white"
                            onClick={() => {
                                onUserInteraction?.();
                                onToggleCollapsed();
                            }}
                        >
                            <PanelRightClose className="h-4 w-4" />
                        </Button>
                    )}
                    {onAutoHideToggle && (
                        <Button
                            variant="ghost"
                            size="icon"
                            aria-label="Toggle auto-hide"
                            title={autoHide ? "Auto-hide is on — panel collapses when idle" : "Auto-hide is off — panel stays open"}
                            className={`h-8 w-8 ${autoHide ? "text-indigo-400" : "text-slate-500"} hover:text-white`}
                            onClick={() => onAutoHideToggle(!autoHide)}
                        >
                            {autoHide ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                        </Button>
                    )}
                    {runs.length > 0 && (
                        <Button
                            variant="ghost"
                            size="sm"
                            onClick={handleDelete}
                            aria-label="Delete chat"
                            title={sessionId && sessionId !== "new" ? "Delete this chat" : "Clear steps"}
                            className="text-slate-400 hover:text-slate-200"
                        >
                            <Trash2 className="h-4 w-4" />
                        </Button>
                    )}
                    <Button
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8 text-slate-500 hover:text-white"
                        onClick={() => setIsMaximized(!isMaximized)}
                    >
                        {isMaximized ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
                    </Button>
                </div>
            </div>

            <Tabs value={activeTab} onValueChange={setActiveTab} className="flex-1 min-h-0 flex flex-col">
                <div className="px-4 pt-2">
                    <TabsList className="w-full grid grid-cols-4 bg-slate-800">
                        <TabsTrigger value="tasks" className="data-[state=active]:bg-indigo-600 data-[state=active]:text-white uppercase text-[10px] font-bold">Tasks</TabsTrigger>
                        <TabsTrigger value="assignments" className="data-[state=active]:bg-indigo-600 data-[state=active]:text-white uppercase text-[10px] font-bold">Assignments</TabsTrigger>
                        <TabsTrigger value="artifacts" className="data-[state=active]:bg-indigo-600 data-[state=active]:text-white uppercase text-[10px] font-bold">Artifacts</TabsTrigger>
                        <TabsTrigger value="browser" className="data-[state=active]:bg-indigo-600 data-[state=active]:text-white uppercase text-[10px] font-bold">Browser View</TabsTrigger>
                    </TabsList>
                </div>

                <TabsContent value="tasks" className="flex-1 min-h-0 p-4 overflow-hidden flex flex-col gap-4">
                    {/* Self Reflection / Status */}
                    <Card className="bg-indigo-900/10 border-indigo-500/20">
                        <CardHeader className="pb-2">
                            <CardTitle className="text-sm font-medium flex items-center gap-2 text-indigo-300">
                                <AlertTriangle className="h-4 w-4 text-yellow-500" />
                                Agent Status: {agentStatus}
                            </CardTitle>
                        </CardHeader>
                        <CardContent>
                            <p className="text-sm text-slate-400 italic">
                                &quot;{totalSteps > 0 ? `Processing step ${totalSteps}...` : "I am standing by. Start a chat to see my execution plan."}&quot;
                            </p>
                            {maturity && (
                                <div
                                    className="mt-2 flex items-center gap-2 flex-wrap"
                                    data-testid="maturity-strip"
                                    title={maturity.source ? `Learning update (${maturity.source})` : "Learning update"}
                                >
                                    <Badge
                                        variant="outline"
                                        className={`text-[10px] uppercase tracking-wide border-indigo-400/40 ${maturity.transition ? "text-green-300 border-green-400/50" : "text-indigo-300"}`}
                                    >
                                        {maturity.tier ?? "student"}
                                    </Badge>
                                    <span className="flex items-center gap-1 text-[10px] text-slate-500">
                                        maturity
                                        <span className="inline-block w-16 h-1 rounded bg-slate-700 overflow-hidden">
                                            <span
                                                className="block h-full bg-green-500 transition-all duration-700"
                                                style={{
                                                    width: `${Math.round(Math.min(1, Math.max(0, maturity.confidence)) * 100)}%`,
                                                }}
                                            />
                                        </span>
                                        {Math.round(Math.min(1, Math.max(0, maturity.confidence)) * 100)}%
                                    </span>
                                    {maturity.transition && maturity.previousTier && (
                                        <span className="text-[10px] text-green-400 font-medium" data-testid="maturity-transition">
                                            promoted: {maturity.previousTier} → {maturity.tier}
                                        </span>
                                    )}
                                </div>
                            )}
                            {pendingProposalCount !== null && pendingProposalCount > 0 && (
                                <Link
                                    href="/approvals"
                                    data-testid="pending-proposals-chip"
                                    title="This agent has data-trigger proposals held for your review"
                                    className="mt-2 inline-flex items-center gap-1.5 rounded-full border border-violet-400/40 bg-violet-500/10 px-2.5 py-1 text-[10px] font-semibold text-violet-300 hover:bg-violet-500/20 transition-colors"
                                >
                                    <AlertTriangle className="h-3 w-3" />
                                    {pendingProposalCount} pending {pendingProposalCount === 1 ? "proposal" : "proposals"} · review
                                </Link>
                            )}
                        </CardContent>
                    </Card>

                    {/* Execution Steps — current run, with reasoning trace */}
                    <Card className="flex-1 min-h-0 flex flex-col overflow-hidden bg-slate-900/50 border-slate-800">
                        <CardHeader className="pb-2">
                            <CardTitle className="text-sm font-medium flex items-center gap-2 text-slate-200">
                                <ListTodo className="h-4 w-4" />
                                Execution Steps ({totalSteps})
                            </CardTitle>
                            {currentRun && (
                                <div className="mt-1 flex items-center justify-between">
                                    {renderRunMeta(currentRun)}
                                    {currentRun.executionId !== "live" && (
                                        <span className="flex items-center gap-1">
                                            <Button
                                                variant="ghost"
                                                size="sm"
                                                aria-label="Thumbs up for run"
                                                title="Good run"
                                                className={`h-6 w-6 p-0 ${currentRun.runFeedback === "thumbs_up" ? "text-green-400" : "text-slate-500 hover:text-slate-300"}`}
                                                onClick={() => handleRunFeedback(currentRun, "thumbs_up")}
                                            >
                                                <ThumbsUp className="h-3 w-3" />
                                            </Button>
                                            <Button
                                                variant="ghost"
                                                size="sm"
                                                aria-label="Thumbs down for run"
                                                title="Bad run"
                                                className={`h-6 w-6 p-0 ${currentRun.runFeedback === "thumbs_down" ? "text-red-400" : "text-slate-500 hover:text-slate-300"}`}
                                                onClick={() => handleRunFeedback(currentRun, "thumbs_down")}
                                            >
                                                <ThumbsDown className="h-3 w-3" />
                                            </Button>
                                        </span>
                                    )}
                                </div>
                            )}
                        </CardHeader>
                        <CardContent className="flex-1 overflow-auto" ref={scrollRef}>
                            {traceLoading && totalSteps === 0 && (
                                <p className="text-xs text-slate-500 flex items-center gap-2">
                                    <Loader2 className="h-3 w-3 animate-spin" /> Loading trace…
                                </p>
                            )}
                            <div className="space-y-3">
                                {totalSteps === 0 && !traceLoading ? (
                                    <p className="text-sm text-slate-500 dark:text-slate-400 italic">No execution steps yet. Send a message to see the agent&apos;s reasoning.</p>
                                ) : (
                                    currentRun?.steps.map((step) => renderStepCard(currentRun, step))
                                )}
                            </div>
                        </CardContent>
                    </Card>

                    {/* Previous runs — history restore + earlier runs this session */}
                    {historyRuns.length > 0 && (
                        <div className="shrink-0 max-h-48 overflow-auto space-y-2">
                            <p className="text-[10px] uppercase font-bold text-slate-500 tracking-wider">Previous runs ({historyRuns.length})</p>
                            {historyRuns.slice().reverse().map((run) => {
                                const expanded = expandedHistory.has(run.executionId);
                                return (
                                    <div key={run.executionId} className="rounded-lg border border-slate-800 bg-slate-900/40">
                                        <button
                                            type="button"
                                            className="w-full px-3 py-2 flex items-center text-left"
                                            onClick={() => toggleHistory(run.executionId)}
                                        >
                                            {expanded
                                                ? <ChevronDown className="h-3.5 w-3.5 text-slate-500 mr-2" />
                                                : <ChevronRight className="h-3.5 w-3.5 text-slate-500 mr-2" />}
                                            <div className="flex-1">{renderRunMeta(run)}</div>
                                            <span className="text-[10px] text-slate-500 ml-2">{run.steps.length} steps</span>
                                        </button>
                                        {expanded && (
                                            <div className="px-3 pb-3 space-y-2">
                                                {run.steps.map((step) => renderStepCard(run, step))}
                                            </div>
                                        )}
                                    </div>
                                );
                            })}
                        </div>
                    )}
                </TabsContent>

                <TabsContent value="assignments" className="flex-1 min-h-0 p-4 overflow-y-auto">
                    <AssignmentPanel agentId={activeAgentId} />
                </TabsContent>

                <TabsContent value="artifacts" className="flex-1 min-h-0 p-0 overflow-hidden relative">
                    <div className="flex flex-col h-full">
                        {/* CanvasHost stays mounted even when nothing is
                            showing: a sidebar click renders a canvas into it
                            via the canvasSync refresh event, and an unmounted
                            host would drop that event. Only its layout space
                            collapses when empty. */}
                        <div className={canvasOpen ? "flex-1 overflow-hidden" : "h-0 overflow-hidden"}>
                            <CanvasHost
                                lastMessage={lastMessage}
                                // Lossless: a canvas:update landing inside a
                                // frame burst is applied, not coalesced away
                                // with the rest of the burst.
                                onSocketMessage={onMessage}
                                sessionId={sessionId}
                                onVisibilityChange={handleCanvasVisibility}
                            />
                        </div>
                        <div className={canvasOpen ? "h-1/3 border-t border-slate-800 shrink-0" : "flex-1 min-h-0"}>
                            <ArtifactSidebar sessionId={sessionId} />
                        </div>
                    </div>
                </TabsContent>

                <TabsContent value="browser" className="flex-1 min-h-0 p-4 h-full">
                    <Card className="h-full flex flex-col bg-slate-900/50 border-slate-800">
                        <CardHeader className="pb-2 border-b border-slate-800">
                            <CardTitle className="text-sm font-medium flex items-center gap-2 text-slate-200">
                                <Globe className="h-4 w-4" />
                                Headless Browser Preview
                            </CardTitle>
                        </CardHeader>
                        <CardContent className="flex-1 bg-slate-950 flex items-center justify-center p-0">
                            <div className="text-center p-4">
                                <Globe className="h-12 w-12 text-slate-700 dark:text-slate-300 mx-auto mb-2 opacity-20" />
                                <p className="text-sm text-slate-500 dark:text-slate-400">
                                    Browser view will appear here when the agent is interacting with web pages.
                                </p>
                            </div>
                        </CardContent>
                    </Card>
                </TabsContent>
            </Tabs>
        </div>
    );
};

export default AgentWorkspace;
