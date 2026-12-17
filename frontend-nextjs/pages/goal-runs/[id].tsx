import React, { useState, useEffect, useCallback } from "react";
import Head from "next/head";
import Link from "next/link";
import { useRouter } from "next/router";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { Loader2, ArrowLeft, Check, X, Play, Ban, FileText, Sparkles, Info, TrendingUp } from "lucide-react";
import {
    getGoalRun, getGoalRunCanvases, resumeGoalRun, resolveCheckpoint,
    advanceGoalRun, cancelGoalRun, distillGoalRun, setSupervisionMode,
    getPromotionEvidence, getGoal, getGoalUtility, setGoalUtility,
    clearGoalUtility, isAssignmentOwnedRun,
    GoalRun, GoalRunCanvas, DecisionEntry, PromotionEvidence, SupervisionMode, Goal,
    GoalUtility, UtilityMetric, UtilityDirection, UtilityTarget,
    AgentLesson, listAgentLessons, teachAgentFromRun,
} from "@/lib/goal-run-api";
import { useUserRole } from "@/lib/user-role";

// Run timeline — the coaching surface (GOAL_RUN_ORCHESTRATION.md §6, §7
// slice 5): the plan, the canvases each step produced, and EVERY decision
// with its rationale. Supervisors coach judgment here: approve or override
// held decisions (the override is recorded in the decision log; for an
// assigned agent, nonblank guidance is also journaled as a lesson on a
// best-effort basis), resolve process checkpoints (quote approval),
// advance/cancel. A guidance banner interprets the current state so the
// supervisor never has to guess what to do ("nothing silent" — the matching
// notifications carry the same guidance and deep-link here via the bell).

const STEP_KIND_LABEL: Record<string, string> = {
    canvas_work: "Canvas",
    integration_action: "Action",
    human_checkpoint: "Checkpoint",
    wait_for: "Wait",
};

export interface RunGuidance {
    tone: "info" | "action" | "success";
    text: string;
}

/** " Current step: Draft the quote." when the run has a live plan step —
    a long-running run is only legible if the operator can see where it is. */
function stepHint(run: GoalRun): string {
    const step = (run.plan || []).find((s) => s.id === run.cursor);
    return step?.title ? ` Current step: ${step.title}.` : "";
}

interface ExactIdentifier {
    key: string;
    value: string;
}

interface WaitConfiguration {
    event: string | null;
    exact: ExactIdentifier[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

/** Only scalar match_exact entries are identifiers. Nested objects/arrays are
    configuration internals, not something a reviewer needs to see. */
function exactIdentifierEntries(value: unknown): ExactIdentifier[] {
    if (!isRecord(value)) return [];
    const entries: ExactIdentifier[] = [];
    for (const [key, raw] of Object.entries(value)) {
        if (typeof raw === "string") {
            // String values keep their exact form, including leading zeroes.
            entries.push({ key, value: raw });
        } else if (typeof raw === "number" && Number.isFinite(raw)) {
            entries.push({ key, value: String(raw) });
        } else if (typeof raw === "boolean") {
            entries.push({ key, value: raw ? "true" : "false" });
        }
    }
    return entries;
}

/** Plan wait steps carry their configured spec at `wait_spec`; read only
    that shape so step internals are never mistaken for wait configuration. */
function readWaitSpec(value: unknown): WaitConfiguration {
    if (!isRecord(value)) return { event: null, exact: [] };
    const event = typeof value.event === "string" && value.event
        ? value.event
        : null;
    return { event, exact: exactIdentifierEntries(value.match_exact) };
}

const RESERVED_WAIT_EVENTS = new Set([
    "timer", "human_checkpoint",
]);

/** A native run sleeping on an external event. Reserved events are handled by
    their own surfaces rather than as an external wait. */
function isNativeExternalWait(run: GoalRun): boolean {
    if (run.status !== "waiting" || isAssignmentOwnedRun(run)) return false;
    const waiting = run.waiting_on;
    if (!isRecord(waiting)) return false;
    if (waiting.watchdog === true || waiting.assignment_wait) return false;
    const event = waiting.event;
    if (typeof event !== "string" || !event.trim()) return false;
    return !RESERVED_WAIT_EVENTS.has(event.trim().toLowerCase());
}

/** ASK_HUMAN can carry the wait spec the agent tried but the router rejected.
    A rejected WAIT is not a configured wait and must never look like one. */
function rejectedWaitProposal(
    pending: DecisionEntry | null,
): WaitConfiguration | null {
    if (!pending ||
        String(pending.decision || "").toUpperCase() !== "ASK_HUMAN") {
        return null;
    }
    const invalid = (pending as unknown as { invalid_decision?: unknown })
        .invalid_decision;
    if (!isRecord(invalid)) return null;
    const decision = typeof invalid.decision === "string"
        ? invalid.decision.toUpperCase()
        : "";
    if (decision !== "WAIT") return null;
    return readWaitSpec(invalid.wait_spec);
}

function stepWaitConfiguration(
    step: GoalRun["plan"][number] | undefined,
): WaitConfiguration | null {
    if (!step || step.kind !== "wait_for") return null;
    const spec = (step as unknown as { wait_spec?: unknown }).wait_spec;
    return isRecord(spec) ? readWaitSpec(spec) : null;
}

function WaitIdentifierList({
    config, title, testId, eventLabel = "Saved event",
    emptyLabel = "No exact identifiers configured.",
}: {
    config: WaitConfiguration;
    title: string;
    testId: string;
    eventLabel?: string;
    emptyLabel?: string;
}) {
    return (
        <div className="rounded-md border border-border bg-muted/30 px-3 py-2 text-sm break-words"
             data-testid={testId}>
            <p className="text-xs font-medium text-muted-foreground">{title}</p>
            {config.event && (
                <p className="mt-1 text-xs break-words"
                   data-testid={`${testId}-event`}>
                    <span className="text-muted-foreground">{eventLabel}: </span>
                    <span className="font-mono break-all">{config.event}</span>
                </p>
            )}
            {config.exact.length > 0 ? (
                <ul className="mt-1 space-y-0.5 text-xs"
                    data-testid={`${testId}-exact`}>
                    {config.exact.map((entry) => (
                        <li key={entry.key} className="break-words">
                            <span className="font-mono break-all">{entry.key}</span>
                            <span className="text-muted-foreground"> = </span>
                            <span className="font-mono break-all">{entry.value}</span>
                        </li>
                    ))}
                </ul>
            ) : (
                <p className="mt-1 text-xs text-muted-foreground"
                   data-testid={`${testId}-empty`}>
                    {emptyLabel}
                </p>
            )}
        </div>
    );
}

interface ParameterUpdateRow {
    path: string;
    current: unknown;
    currentPresent: boolean;
    proposed: unknown;
}

/** Mirror the backend's one-level merge. A nested dict keeps its untouched
    keys and takes only the proposed nested keys; every other value replaces. */
function parameterUpdateRows(
    parameters: Record<string, unknown>,
    updates: Record<string, unknown>,
): ParameterUpdateRow[] {
    const rows: ParameterUpdateRow[] = [];
    for (const [key, update] of Object.entries(updates)) {
        const currentPresent = Object.prototype.hasOwnProperty.call(
            parameters, key);
        const current = parameters[key];
        if (isRecord(current) && isRecord(update)) {
            for (const [nestedKey, proposed] of Object.entries(update)) {
                rows.push({
                    path: `${key}.${nestedKey}`,
                    current: current[nestedKey],
                    currentPresent: Object.prototype.hasOwnProperty.call(
                        current, nestedKey),
                    proposed,
                });
            }
            continue;
        }
        rows.push({ path: key, current, currentPresent, proposed: update });
    }
    return rows;
}

/** Missing, null, false and zero stay visibly distinct. */
function formatParameterValue(value: unknown, present: boolean): string {
    if (!present) return "missing";
    if (value === null) return "null";
    if (value === undefined) return "undefined";
    if (typeof value === "string") return value === "" ? '""' : value;
    if (typeof value === "number" || typeof value === "boolean") {
        return String(value);
    }
    try {
        const json = JSON.stringify(value);
        if (typeof json === "string") return json;
    } catch {
        /* fall back to String below */
    }
    return String(value);
}

function ParameterUpdatesPreview({
    parameters, updates,
}: {
    parameters: Record<string, unknown>;
    updates: Record<string, unknown>;
}) {
    const rows = parameterUpdateRows(parameters, updates);
    if (rows.length === 0) return null;
    return (
        <div className="break-words rounded-md border border-border bg-muted/30 px-3 py-2"
             data-testid="parameter-updates">
            <p className="text-xs font-medium">Proposed parameter changes</p>
            <p className="mt-1 text-xs text-muted-foreground">
                Only affected fields are shown. These changes apply if you
                approve. Compare each current value with its proposed value.
            </p>
            <div className="mt-2 overflow-x-auto">
                <table className="w-full table-fixed text-xs">
                    <caption className="sr-only">
                        Current and proposed parameter values
                    </caption>
                    <thead>
                        <tr className="text-left text-muted-foreground">
                            <th scope="col" className="w-1/3 pr-2 font-medium">
                                Field
                            </th>
                            <th scope="col" className="w-1/3 pr-2 font-medium">
                                Current
                            </th>
                            <th scope="col" className="w-1/3 font-medium">
                                Proposed
                            </th>
                        </tr>
                    </thead>
                    <tbody>
                        {rows.map((row) => (
                            <tr key={row.path}
                                data-testid="parameter-update-row">
                                <th scope="row"
                                    className="break-all break-words whitespace-pre-wrap py-1 pr-2 text-left align-top font-mono font-normal">
                                    {row.path}
                                </th>
                                <td className="break-all break-words whitespace-pre-wrap py-1 pr-2 align-top"
                                    data-testid="parameter-update-current">
                                    {formatParameterValue(
                                        row.current, row.currentPresent)}
                                </td>
                                <td className="break-all break-words whitespace-pre-wrap py-1 align-top font-medium"
                                    data-testid="parameter-update-proposed">
                                    {formatParameterValue(row.proposed, true)}
                                </td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </div>
    );
}

/** What the supervisor should know/do RIGHT NOW, per state. */
export function guidanceFor(run: GoalRun): RunGuidance {
    if (run.status === "paused_hitl" || run.pending_decision) {
        if (!isAssignmentOwnedRun(run) &&
            rejectedWaitProposal(run.pending_decision)) {
            return {
                tone: "action",
                text: "The proposed wait was rejected. Compare the conditions below, then choose Override with guidance to correct them.",
            };
        }
        return {
            tone: "action",
            text: "Approve or override with guidance. Overrides are recorded in the decision log. For assigned agents, check the lessons on this page to see whether the guidance was saved.",
        };
    }
    if (run.status === "waiting") {
        const spec = run.waiting_on as { event?: string; deadline?: string } | null;
        if (isNativeExternalWait(run)) {
            return {
                tone: "info",
                text: `Sleeping until an external event (${spec?.event ?? "…"})${spec?.deadline ? ` — next wake by ${spec.deadline}` : ""}. You'll be notified when it wakes.`,
            };
        }
        const what = spec?.event === "human_checkpoint"
            ? "your approval at the checkpoint below"
            : `an external event (${spec?.event ?? "…"})`;
        return {
            tone: "info",
            text: `This run is sleeping until ${what}${spec?.deadline ? ` — next wake by ${spec.deadline}` : ""}. Nothing to do right now; you'll be notified when it wakes.`,
        };
    }
    if (run.status === "achieved") {
        return {
            tone: "success",
            text: "Goal achieved. Distill this run into a playbook draft — it queues for review in the Training panel.",
        };
    }
    if (run.status === "cancelled" || run.status === "failed") {
        return {
            tone: "info",
            text: "This run ended before reaching its goal. Check the decision log for corrections.",
        };
    }
    if (run.supervision_mode === "training") {
        return {
            tone: "action",
            text: "Training mode — every decision this agent makes waits for your approval before it executes. Approve what looks right; override with guidance what doesn't.",
        };
    }
    if (run.supervision_mode === "autonomous") {
        return {
            tone: "info",
            text: `Autonomous mode — the run executes on its own with guardrails only (replan budget, stuck detector, send gates). You'll be notified at checkpoints and on outcome.${stepHint(run)}`,
        };
    }
    if (run.status === "active" && !run.cursor) {
        // A run with no cursor and no plan steps is a dead end the operator
        // must resolve by hand (start=False staging, or a replan that emptied
        // the plan). Say so instead of promising autonomous progress.
        return {
            tone: "action",
            text: "This run is active but has no current step. Use Advance to have the router re-decide, or cancel it.",
        };
    }
    return {
        tone: "info",
        text: `Shadow mode — decisions execute and are logged with their rationale below. Only guardrails (big replans, stuck loops) pause for you.${stepHint(run)}`,
    };
}

import type { PolicyReview } from "@/lib/goal-run-api";

function policyReviewDisplay(review: PolicyReview) {
  const reason =
    typeof review.reason === "string" ? review.reason.trim() : "";

  const ruleNames = Array.from(
    new Set(
      (Array.isArray(review.rule_names) ? review.rule_names : [])
        .filter((name): name is string => typeof name === "string")
        .map((name) => name.trim())
        .filter(Boolean),
    ),
  );

  return { reason, ruleNames };
}

function PolicyReviewNotice({ review }: { review: PolicyReview }) {
  // Deliberately reads only public display fields; never touches
  // rule_bindings or fingerprint.
  const { reason, ruleNames } = policyReviewDisplay(review);

  return (
    <div
      className="rounded-md border bg-muted/40 px-3 py-2 text-sm break-words"
      data-testid="policy-review"
    >
      <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
        Supervision rule
      </p>
      <p className="mt-1" data-testid="policy-review-reason">
        {reason || "A supervision rule requires human review."}
      </p>
      {ruleNames.length > 0 && (
        <ul className="mt-1 list-disc pl-4 text-xs text-muted-foreground"
            aria-label="Matched rules" data-testid="policy-review-rules">
          {ruleNames.map((name) => <li key={name}>{name}</li>)}
        </ul>
      )}
    </div>
  );
}

const MODES: SupervisionMode[] = ["training", "shadow", "autonomous"];

const UTILITY_METRICS: Array<{ value: UtilityMetric; label: string }> = [
    { value: "human_interventions", label: "Human interventions" },
    { value: "steps_executed", label: "Steps executed" },
    { value: "replan_count", label: "Replans" },
];

const UTILITY_DIRECTIONS: Array<{
    value: UtilityDirection;
    label: string;
}> = [
    { value: "minimize", label: "Lower is better" },
    { value: "maximize", label: "Higher is better" },
];

const MODE_HINT: Record<SupervisionMode, string> = {
    training: "every decision waits for approval",
    shadow: "decisions execute; guardrails pause for you",
    autonomous: "runs alone; checkpoints still notify you",
};

export default function GoalRunDetailPage() {
    const router = useRouter();
    const { id } = router.query;
    const { role, isSupervisor, userId } = useUserRole();
    // Role-based, generalized: a run is worked by its OWNER (whoever started
    // it) or any supervisor. team_lead+ additionally owns the org-shaping
    // acts — mode changes, promotion evidence, distillation. Fail-open on
    // unknown role (transient /api/auth/me failure): the backend enforces.
    const roleKnown = Boolean(role);
    const canSupervise = !roleKnown || isSupervisor;
    const [run, setRun] = useState<GoalRun | null>(null);
    const [goal, setGoal] = useState<Goal | null>(null);
    const [canvases, setCanvases] = useState<GoalRunCanvas[]>([]);
    const [promotion, setPromotion] = useState<PromotionEvidence | null>(null);
    // GOAL-02 utility target/ranking. Read is workspace-scoped on the backend
    // and available to any signed-in member; mutation is team_lead+ only.
    const [utility, setUtility] = useState<GoalUtility | null>(null);
    const [utilityLoading, setUtilityLoading] = useState(false);
    const [utilityError, setUtilityError] = useState<string | null>(null);
    const [utilityBusy, setUtilityBusy] = useState(false);
    const [utilityNotice, setUtilityNotice] = useState<string | null>(null);
    const [utilityNoticeError, setUtilityNoticeError] = useState(false);
    const [utilityMetric, setUtilityMetric] = useState<UtilityMetric>(
        "human_interventions");
    const [utilityDirection, setUtilityDirection] = useState<UtilityDirection>(
        "minimize");
    const [utilityDescription, setUtilityDescription] = useState("");
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [guidance, setGuidance] = useState("");
    // Scope of the coaching the supervisor is giving. An override is a
    // correction recorded in the decision log; when it is journaled as a
    // lesson, that lesson can be deal-specific ("this goal only") or standing
    // guidance for all of the agent's work. Default global keeps the
    // historical behaviour of overrides.
    const [guidanceScope, setGuidanceScope] = useState<'global' | 'goal'>('global');
    const [busy, setBusy] = useState(false);
    // Coaching panel: teach a rule from here + see the lessons journal.
    const [teachLesson, setTeachLesson] = useState("");
    const [teachScope, setTeachScope] = useState<'goal' | 'global'>('goal');
    const [teachBusy, setTeachBusy] = useState(false);
    const [teachNotice, setTeachNotice] = useState<string | null>(null);
    const [lessons, setLessons] = useState<AgentLesson[]>([]);
    // Owner check needs the run, so it is derived after load; undefined user
    // id (mocked/unknown) fails closed on ownership but stays supervisor-open.
    const isOwner = Boolean(
        userId && run?.created_by && String(userId) === String(run.created_by));
    const canActOnRun = canSupervise || isOwner;
    const runStatus = run?.status;
    const assignmentOwned = isAssignmentOwnedRun(run);

    const load = useCallback(async (silent = false) => {
        if (typeof id !== "string") return;
        try {
            const r = await getGoalRun(id);
            setRun(r);
            setCanvases(await getGoalRunCanvases(id));
            // The goal's TITLE is the run's identity to a human — a UUID is
            // not a goal. Advisory: a goal fetch failure must not hide the run.
            getGoal(r.goal_id)
                .then(setGoal)
                .catch(() => { /* title falls back to the id */ });
            setError(null);
        } catch (e: any) {
            if (!silent) setError(e?.message || "Failed to load run");
        } finally {
            if (!silent) setLoading(false);
        }
    }, [id]);

    useEffect(() => { void load(); }, [load]);

    const loadUtility = useCallback(async (goalId: string) => {
        setUtilityLoading(true);
        setUtilityError(null);
        try {
            const next = await getGoalUtility(goalId);
            setUtility(next);
            if (next.target) {
                setUtilityMetric(next.target.metric);
                setUtilityDirection(next.target.direction);
                setUtilityDescription(next.target.description || "");
            }
        } catch (e: any) {
            setUtility(null);
            setUtilityError(
                e?.message || "Could not load the goal's utility target.");
        } finally {
            setUtilityLoading(false);
        }
    }, []);

    useEffect(() => {
        if (run?.goal_id) void loadUtility(run.goal_id);
    }, [run?.goal_id, loadUtility]);

    const saveUtility = useCallback(async () => {
        if (!run || !canSupervise) return;
        setUtilityBusy(true);
        setUtilityNotice(null);
        setUtilityNoticeError(false);
        try {
            const target: UtilityTarget = {
                metric: utilityMetric,
                direction: utilityDirection,
                source: "goal_run",
                ...(utilityDescription.trim()
                    ? { description: utilityDescription.trim() }
                    : {}),
            };
            await setGoalUtility(run.goal_id, target);
            setUtilityNotice(
                "Utility target saved. Completed trajectories will rank on reload.");
            await loadUtility(run.goal_id);
        } catch (e: any) {
            setUtilityNotice(e?.message || "Could not save the utility target.");
            setUtilityNoticeError(true);
        } finally {
            setUtilityBusy(false);
        }
    }, [
        run, canSupervise, utilityMetric, utilityDirection, utilityDescription,
        loadUtility,
    ]);

    const clearUtility = useCallback(async () => {
        if (!run || !canSupervise) return;
        setUtilityBusy(true);
        setUtilityNotice(null);
        setUtilityNoticeError(false);
        try {
            await clearGoalUtility(run.goal_id);
            setUtilityNotice(
                "Utility target cleared. No trajectory is ranked until a supervisor sets one.");
            await loadUtility(run.goal_id);
        } catch (e: any) {
            setUtilityNotice(e?.message || "Could not clear the utility target.");
            setUtilityNoticeError(true);
        } finally {
            setUtilityBusy(false);
        }
    }, [run, canSupervise, loadUtility]);

    // A long-running run advances on its own (wake, timer, canvas edit
    // elsewhere). Poll quietly while non-terminal so the timeline — and the
    // finish — are observable without a manual refresh.
    useEffect(() => {
        if (!runStatus || ["achieved", "failed", "cancelled"].includes(runStatus)) return;
        const tick = () => {
            if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
            void load(true);
        };
        const timer = setInterval(tick, 10000);
        return () => clearInterval(timer);
    }, [runStatus, load]);

    // Promotion evidence is advisory supervisor material (team_lead+ on the
    // backend) — only fetched for users who can act on it.
    useEffect(() => {
        if (typeof id !== "string" || !run?.agent_id || !canSupervise) return;
        let cancelled = false;
        getPromotionEvidence(run.agent_id)
            .then((e) => { if (!cancelled) setPromotion(e); })
            .catch(() => { /* advisory only — silence is fine */ });
        return () => { cancelled = true; };
    }, [id, run?.agent_id, canSupervise]);

    // The agent's lessons journal — the coaching panel's feedback loop.
    // Reloaded after every teach/override; an override's lesson is best
    // effort, so the journal may not reflect it.
    const loadLessons = useCallback(async () => {
        if (typeof id !== "string" || !run?.agent_id) return;
        try {
            setLessons(await listAgentLessons(run.agent_id, run.goal_id, 20));
        } catch {
            /* advisory: never block the run view */
        }
    }, [id, run?.agent_id, run?.goal_id]);

    useEffect(() => { void loadLessons(); }, [loadLessons]);

    const handleTeach = useCallback(async () => {
        const lesson = teachLesson.trim();
        if (!lesson || !run?.agent_id) return;
        setTeachBusy(true);
        setTeachNotice(null);
        try {
            const res = await teachAgentFromRun(run.agent_id, lesson, {
                scope: teachScope,
                goalId: run.goal_id,
            });
            const where = teachScope === "goal"
                ? "this goal" : "all of this agent's work";
            setTeachNotice(
                res?.status === "ok"
                    ? `Lesson saved for ${where} — it applies from the next decision.`
                    : `Lesson not saved (${res?.status || "unknown"}).`,
            );
            setTeachLesson("");
            await loadLessons();
        } catch (e: any) {
            setTeachNotice(e?.message || "Could not save that lesson.");
        } finally {
            setTeachBusy(false);
        }
    }, [teachLesson, teachScope, run?.agent_id, run?.goal_id, loadLessons]);

    // The action's return value is intentionally ignored (some mutations
    // return the verified outcome, e.g. resolveCheckpoint); the refreshed
    // run is the single source of truth after a successful call.
    const act = useCallback(async (fn: () => Promise<unknown>, successMsg?: string) => {
        setBusy(true);
        try {
            await fn();
            if (successMsg) toast.success(successMsg);
            await load();
        } catch (e: any) {
            // A stale review conflict means the run now shows a NEWER pending
            // decision. Refresh it (without clearing the message) so the
            // supervisor reviews the updated text and deliberately clicks
            // again; never silently attach the new binding to the old click.
            if (e?.status === 409) {
                await load(true);
            }
            setError(e?.message || "Action failed");
            toast.error(e?.message || "Action failed");
        } finally {
            setBusy(false);
        }
    }, [load]);

    const handleDistill = useCallback(() => {
        if (typeof id !== "string") return;
        void act(async () => {
            const draft = await distillGoalRun(id);
            toast.success(`Playbook draft "${draft.name}" queued for review in the Training panel`);
        });
    }, [id, act]);

    const handleMode = useCallback((mode: SupervisionMode) => {
        if (typeof id !== "string") return;
        void act(async () => {
            await setSupervisionMode(id, mode);
            toast.success(`Supervision mode set to ${mode}`);
        }, `Supervision mode set to ${mode}`);
    }, [id, act]);

    if (loading) {
        return <div className="container mx-auto py-8 flex items-center gap-2 text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading run…
        </div>;
    }
    if (error && !run) {
        return <div className="container mx-auto py-8 text-sm text-destructive">{error}</div>;
    }
    if (!run) return null;

    const pending = run.pending_decision;
    const proposedUpdates = pending?.parameter_updates;
    let pendingParameterUpdates: Record<string, unknown> | null = null;
    if (!assignmentOwned &&
        isRecord(proposedUpdates) &&
        Object.keys(proposedUpdates).length > 0) {
        pendingParameterUpdates = proposedUpdates;
    }
    // The exact reviewed binding for the public approval. The backend refuses
    // an unbound/stale approval instead of applying it to a newer decision.
    const pendingReview = pending
        ? {
            decision_id: pending.decision_id,
            decision_generation: pending.decision_generation,
            decision_binding: pending.decision_binding,
        }
        : null;
    const terminal = ["achieved", "failed", "cancelled"].includes(run.status);
    const utilityTarget = utility?.target ?? null;
    const utilityEligible = (utility?.ranking || []).filter((e) => e.eligible);
    const utilityWithheld = (utility?.ranking || []).filter((e) => !e.eligible);
    const pendingCheckpointHitl = run.status === "waiting" &&
        (run.waiting_on as { event?: string; match?: { hitl_id?: string } } | null)?.event === "human_checkpoint"
        ? (run.waiting_on as { match?: { hitl_id?: string } }).match?.hitl_id
        : undefined;
    const nativeExternalWait = isNativeExternalWait(run);
    const waitConfiguration = nativeExternalWait
        ? readWaitSpec(run.waiting_on)
        : null;
    const rejectedWait = assignmentOwned
        ? null
        : rejectedWaitProposal(pending);
    const cursorWaitConfiguration = assignmentOwned
        ? null
        : stepWaitConfiguration(
            run.plan.find((step) => step.id === run.cursor));

    return (
        <div className="container mx-auto py-8 max-w-4xl" data-testid="goal-run-detail">
            <Head><title>{goal?.title ? `Goal run — ${goal.title}` : `Goal Run ${run.id.slice(0, 8)}`}</title></Head>
            <Button variant="ghost" size="sm" onClick={() => router.push("/goal-runs")} className="mb-4">
                <ArrowLeft className="h-4 w-4" /> All runs
            </Button>

            <div className="flex items-start justify-between gap-4 mb-6 flex-wrap">
                <div>
                    <h1 className="text-2xl font-semibold flex items-center gap-2 flex-wrap"
                        data-testid="run-goal-heading">
                        {goal?.title || `Goal ${run.goal_id.slice(0, 8)}…`}
                        <Badge variant="outline">{run.status.replace("_", " ")}</Badge>
                        <Badge variant="outline">{run.supervision_mode}</Badge>
                        {run.role && <Badge variant="outline">{run.role}</Badge>}
                    </h1>
                    <p className="text-sm text-muted-foreground mt-1">
                        {run.steps_executed} steps · {run.replan_count} replans ·{" "}
                        {run.human_interventions} human interventions
                        {goal?.description ? ` · ${goal.description}` : ""}
                    </p>
                </div>
                <div className="flex gap-2 flex-wrap items-center">
                    {canActOnRun && (
                        <>
                            {!terminal && canSupervise && (
                                <div className="flex items-center gap-1 mr-1" data-testid="mode-switcher">
                                    {MODES.map((m) => (
                                        <Button key={m} size="sm"
                                                variant={run.supervision_mode === m ? "default" : "ghost"}
                                                disabled={busy || run.supervision_mode === m}
                                                title={MODE_HINT[m]}
                                                onClick={() => handleMode(m)}>
                                            {m}
                                        </Button>
                                    ))}
                                </div>
                            )}
                            {terminal && canSupervise && (
                                <Button size="sm" variant="outline" disabled={busy} onClick={handleDistill}
                                        data-testid="distill-button">
                                    <Sparkles className="h-4 w-4" /> Distill to playbook
                                </Button>
                            )}
                            {!terminal && (
                                <>
                                    {!assignmentOwned && (
                                        <Button size="sm" variant="outline" disabled={busy}
                                                onClick={() => void act(() => advanceGoalRun(run.id), "Advanced one decision cycle")}>
                                            <Play className="h-4 w-4" /> Advance
                                        </Button>
                                    )}
                                    <Button size="sm" variant="outline" disabled={busy}
                                            onClick={() => void act(async () => {
                                                await cancelGoalRun(run.id);
                                                toast.success("Run cancelled");
                                                router.push("/goal-runs");
                                            })}>
                                        <Ban className="h-4 w-4" /> Cancel
                                    </Button>
                                </>
                            )}
                        </>
                    )}
                </div>
            </div>

            {roleKnown && !canActOnRun && (
                <div className="mb-6 rounded-md border border-border bg-muted/40 px-3 py-2 text-sm text-muted-foreground"
                     data-testid="read-only-banner">
                    Read-only view — this run is worked by whoever started it and by
                    supervisors (team_lead or higher). The timeline below is the full
                    record of what this agent decided and why.
                </div>
            )}

            {assignmentOwned && (
                <div className="mb-6 rounded-md border border-border bg-muted/40 px-3 py-2 text-sm text-muted-foreground"
                     data-testid="assignment-continuation">
                    This run is driven by its durable assignment. The plan here is a
                    read-only projection — continue the work and any approvals in the{" "}
                    <Link href="/assignments" className="underline">
                        assignment panel
                    </Link>.
                </div>
            )}

            {(() => {
                const g = guidanceFor(run);
                const toneClass = g.tone === "action"
                    ? "border-amber-500/50 bg-amber-500/10 text-amber-900 dark:text-amber-200"
                    : g.tone === "success"
                        ? "border-emerald-500/50 bg-emerald-500/10 text-emerald-900 dark:text-emerald-200"
                        : "border-border bg-muted/40 text-muted-foreground";
                return (
                    <div className={`mb-6 flex items-start gap-2 rounded-md border px-3 py-2 text-sm ${toneClass}`}
                         data-testid="run-guidance">
                        <Info className="h-4 w-4 mt-0.5 shrink-0" />
                        <span>{g.text}</span>
                    </div>
                );
            })()}

            {error && <p className="text-sm text-destructive mb-4">{error}</p>}

            {/* Native external wait: expose the saved event and only the exact
                scalar identifiers the reviewer needs — never the full payload. */}
            {nativeExternalWait && waitConfiguration && (
                <div className="mb-6" data-testid="external-wait">
                    <WaitIdentifierList
                        config={waitConfiguration}
                        title="Saved external wait conditions"
                        testId="waiting-conditions"
                    />
                </div>
            )}

            {/* Training/shadow checkpoint: the held decision, with rationale. */}
            {pending && (
                <Card className="mb-6 border-primary/50" data-testid="pending-decision">
                    <CardHeader className="pb-2">
                        <CardTitle className="text-base">Held for your approval — {pending.decision}</CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-3">
                        <p className="text-sm">{pending.rationale}</p>
                        {pending.policy_review && (
                            <PolicyReviewNotice review={pending.policy_review} />
                        )}
                        {pendingParameterUpdates && (
                            <ParameterUpdatesPreview
                                parameters={run.parameters || {}}
                                updates={pendingParameterUpdates}
                            />
                        )}
                        {!assignmentOwned && rejectedWait && (
                            <div className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm break-words"
                                 data-testid="rejected-wait">
                                <p className="font-medium"
                                   data-testid="rejected-wait-proposal">
                                    Rejected proposal: WAIT — not a configured condition
                                </p>
                                <p className="mt-1 text-xs text-muted-foreground">
                                    Approving alone does not install this wait. Override
                                    with guidance naming the event and exact identifiers
                                    the agent should wait for.
                                </p>
                                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                                    <WaitIdentifierList
                                        config={rejectedWait}
                                        title="Proposed wait"
                                        testId="rejected-wait-proposed"
                                        eventLabel="Event"
                                        emptyLabel="No exact identifiers proposed."
                                    />
                                    {cursorWaitConfiguration && (
                                        <WaitIdentifierList
                                            config={cursorWaitConfiguration}
                                            title="Configured on current step"
                                            testId="rejected-wait-configured"
                                            eventLabel="Configured event"
                                        />
                                    )}
                                </div>
                            </div>
                        )}
                        {assignmentOwned && (
                            <p className="text-sm text-muted-foreground" data-testid="assignment-pending-note">
                                This decision belongs to the durable assignment. Resolve it
                                from the assignment panel, not the native goal loop.
                            </p>
                        )}
                        {canActOnRun && !assignmentOwned && (
                            <>
                                <Textarea
                                    placeholder="What should the agent do differently? (optional)"
                                    value={guidance}
                                    onChange={(e) => setGuidance(e.target.value)}
                                    data-testid="guidance-input"
                                />
                                <div className="flex flex-wrap gap-2">
                                    <Button size="sm" disabled={busy}
                                            onClick={() => void act(() => resumeGoalRun(run.id, true, undefined, undefined, pendingReview), "Approved — the run continues")}>
                                        <Check className="h-4 w-4" /> Approve
                                    </Button>
                                    <Button size="sm" variant="destructive" disabled={busy}
                                            data-testid="override-with-guidance"
                                            onClick={() => void act(
                                                () => resumeGoalRun(run.id, false, guidance, guidanceScope, pendingReview),
                                                "Override recorded.",
                                            ).then(loadLessons)}>
                                        <X className="h-4 w-4" /> Override with guidance
                                    </Button>
                                </div>
                                {/* Scope to use if the override is journaled as a lesson. */}
                                <label className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                                    <span>Apply this guidance to</span>
                                    <select
                                        value={guidanceScope}
                                        onChange={(e) => setGuidanceScope(e.target.value as 'global' | 'goal')}
                                        className="h-7 rounded-md border bg-background px-1.5 text-xs"
                                        data-testid="guidance-scope"
                                    >
                                        <option value="global">All of this agent&apos;s work</option>
                                        <option value="goal">This goal only</option>
                                    </select>
                                </label>
                            </>
                        )}
                    </CardContent>
                </Card>
            )}

            {/* Coaching: a long run is where a supervisor most needs to teach.
                The override above is recorded in the decision log and may
                journal a lesson on a best-effort basis for assigned agents;
                the box here teaches directly. The list below is the journal
                read back. */}
            <Card className="mb-6" data-testid="run-coaching">
                <CardHeader className="pb-2">
                    <CardTitle className="text-base">Coaching</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                    {run.agent_id ? (
                        <Link
                            href={`/chat?agent_id=${encodeURIComponent(run.agent_id)}&goal_run_id=${encodeURIComponent(run.id)}`}
                            className="inline-flex items-center gap-1.5 text-sm text-primary hover:underline"
                            data-testid="chat-with-run-agent"
                        >
                            Chat with this agent →
                        </Link>
                    ) : (
                        <p className="text-sm text-muted-foreground">
                            This run has no agent attached, so there is nothing to coach.
                        </p>
                    )}

                    {canActOnRun && run.agent_id && (
                        <>
                            <Textarea
                                placeholder="Teach a permanent rule — e.g. “Always confirm the price with the lead before quoting”"
                                value={teachLesson}
                                onChange={(e) => setTeachLesson(e.target.value)}
                                data-testid="run-teach-input"
                            />
                            <div className="flex flex-wrap items-center gap-2">
                                <label className="flex items-center gap-2 text-xs text-muted-foreground">
                                    <span>Applies to</span>
                                    <select
                                        value={teachScope}
                                        onChange={(e) => setTeachScope(e.target.value as 'goal' | 'global')}
                                        className="h-7 rounded-md border bg-background px-1.5 text-xs"
                                        data-testid="run-teach-scope"
                                    >
                                        <option value="goal">This goal only</option>
                                        <option value="global">All of this agent&apos;s work</option>
                                    </select>
                                </label>
                                <Button size="sm" disabled={teachBusy || !teachLesson.trim()}
                                        onClick={() => void handleTeach()}
                                        data-testid="run-teach-submit">
                                    {teachBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
                                    Teach
                                </Button>
                            </div>
                            {teachNotice && (
                                <p className="text-xs text-muted-foreground" role="status"
                                   data-testid="run-teach-notice">{teachNotice}</p>
                            )}
                        </>
                    )}

                    <div data-testid="run-lessons">
                        <p className="text-xs font-medium text-muted-foreground">
                            Lessons journal{" "}
                            <span className="font-normal">
                                ({lessons.length})
                            </span>
                        </p>
                        {lessons.length === 0 ? (
                            <p className="text-xs text-muted-foreground">
                                Nothing yet — taught rules and any override guidance
                                the journal recorded appear here.
                            </p>
                        ) : (
                            <ul className="mt-1 space-y-1">
                                {lessons.slice(0, 6).map((l, i) => (
                                    <li key={l.id || `${i}-${l.learned_at}`}
                                        className="flex items-start gap-2 text-xs"
                                        data-testid="run-lesson">
                                        <Badge
                                            variant="outline"
                                            className="mt-0.5 shrink-0 text-[9px]"
                                            title={l.scope === "goal"
                                                ? "Applies only while working this goal"
                                                : "Applies to all of this agent's work"}
                                            data-testid={`run-lesson-scope-${l.scope}`}
                                        >
                                            {l.scope === "goal" ? "this goal" : "all work"}
                                        </Badge>
                                        <span className="break-words">{l.text}</span>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </div>
                </CardContent>
            </Card>

            {/* GOAL-02: the goal's persisted optimization signal. Members can
                read the ranking; only a supervisor may change the target. The
                card is deliberately separate from run status: utility never
                completes a goal, it only ranks completed trajectories. */}
            <Card className="mb-6" data-testid="goal-utility-card">
                <CardHeader className="pb-2">
                    <CardTitle className="text-base flex items-center gap-2">
                        <TrendingUp className="h-4 w-4" /> Goal utility target
                    </CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                    <p className="text-xs text-muted-foreground">
                        An optional supervisor signal for comparing completed runs
                        of this goal. It never changes the goal&apos;s status or
                        progress and is not a substitute for the goal criteria.
                    </p>

                    {utilityLoading ? (
                        <p className="flex items-center gap-2 text-sm text-muted-foreground"
                           data-testid="goal-utility-loading">
                            <Loader2 className="h-4 w-4 animate-spin" /> Loading utility target…
                        </p>
                    ) : utilityError ? (
                        <div className="space-y-2" data-testid="goal-utility-error">
                            <p className="text-sm text-destructive">{utilityError}</p>
                            <Button size="sm" variant="outline"
                                    onClick={() => {
                                        if (run?.goal_id) void loadUtility(run.goal_id);
                                    }}
                                    data-testid="goal-utility-retry">
                                Retry
                            </Button>
                        </div>
                    ) : (
                        <>
                            {utilityTarget ? (
                                <div className="flex flex-wrap items-center gap-2 text-sm"
                                     data-testid="goal-utility-target">
                                    <Badge variant="secondary">
                                        {UTILITY_METRICS.find(
                                            (m) => m.value === utilityTarget.metric,
                                        )?.label || utilityTarget.metric}
                                    </Badge>
                                    <span className="text-muted-foreground">
                                        {utilityTarget.direction === "minimize"
                                            ? "lower is better"
                                            : "higher is better"}
                                        {" · "}
                                        {utilityTarget.source}
                                    </span>
                                    {utilityTarget.description ? (
                                        <span className="text-muted-foreground">
                                            · {utilityTarget.description}
                                        </span>
                                    ) : null}
                                </div>
                            ) : (
                                <p className="text-sm text-muted-foreground"
                                   data-testid="goal-utility-no-target">
                                    No utility target is set. Completed runs are not
                                    ranked until a supervisor sets one.
                                </p>
                            )}

                            {canSupervise ? (
                                <div className="grid gap-2 sm:grid-cols-2"
                                     data-testid="goal-utility-editor">
                                    <label className="text-xs text-muted-foreground">
                                        Measure
                                        <select
                                            className="mt-1 w-full rounded border bg-background p-2 text-sm"
                                            value={utilityMetric}
                                            onChange={(e) => setUtilityMetric(
                                                e.target.value as UtilityMetric)}
                                            data-testid="goal-utility-metric">
                                            {UTILITY_METRICS.map((metric) => (
                                                <option key={metric.value}
                                                        value={metric.value}>
                                                    {metric.label}
                                                </option>
                                            ))}
                                        </select>
                                    </label>
                                    <label className="text-xs text-muted-foreground">
                                        Preference
                                        <select
                                            className="mt-1 w-full rounded border bg-background p-2 text-sm"
                                            value={utilityDirection}
                                            onChange={(e) => setUtilityDirection(
                                                e.target.value as UtilityDirection)}
                                            data-testid="goal-utility-direction">
                                            {UTILITY_DIRECTIONS.map((direction) => (
                                                <option key={direction.value}
                                                        value={direction.value}>
                                                    {direction.label}
                                                </option>
                                            ))}
                                        </select>
                                    </label>
                                    <label className="text-xs text-muted-foreground sm:col-span-2">
                                        Description (optional)
                                        <input
                                            className="mt-1 w-full rounded border bg-background p-2 text-sm"
                                            value={utilityDescription}
                                            onChange={(e) => setUtilityDescription(
                                                e.target.value)}
                                            placeholder="e.g. prefer runs that need less supervision"
                                            data-testid="goal-utility-description" />
                                    </label>
                                    <div className="flex flex-wrap gap-2 sm:col-span-2">
                                        <Button size="sm" disabled={utilityBusy}
                                                onClick={() => void saveUtility()}
                                                data-testid="goal-utility-save">
                                            {utilityBusy ? (
                                                <Loader2 className="h-4 w-4 animate-spin" />
                                            ) : null}
                                            Save target
                                        </Button>
                                        {utilityTarget ? (
                                            <Button size="sm" variant="outline"
                                                    disabled={utilityBusy}
                                                    onClick={() => void clearUtility()}
                                                    data-testid="goal-utility-clear">
                                                Clear target
                                            </Button>
                                        ) : null}
                                    </div>
                                </div>
                            ) : (
                                <p className="text-xs text-muted-foreground"
                                   data-testid="goal-utility-readonly">
                                    Only a supervisor (team lead or higher) can change
                                    the utility target. You can still see the ranking.
                                </p>
                            )}

                            {utilityNotice ? (
                                <p className={`text-xs ${utilityNoticeError
                                    ? "text-destructive"
                                    : "text-muted-foreground"}`}
                                   role="status"
                                   data-testid="goal-utility-notice">
                                    {utilityNotice}
                                </p>
                            ) : null}

                            {utilityTarget ? (
                                <div className="rounded-md border border-border p-3"
                                     data-testid="goal-utility-ranking">
                                    <p className="text-xs font-medium text-muted-foreground">
                                        Ranked completed trajectories{" "}
                                        <span className="font-normal">
                                            ({utility?.eligible_count ?? 0} eligible)
                                        </span>
                                    </p>
                                    {utilityEligible.length === 0 ? (
                                        <p className="mt-1 text-sm text-muted-foreground"
                                           data-testid="goal-utility-no-eligible">
                                            No eligible completed trajectory yet.
                                            Achieved runs with a known metric appear
                                            here.
                                        </p>
                                    ) : (
                                        <ol className="mt-2 space-y-1">
                                            {utilityEligible.map((entry) => (
                                                <li key={entry.id}
                                                    className="flex items-center justify-between gap-3 text-sm"
                                                    data-testid="goal-utility-entry">
                                                    <span className="flex items-center gap-2">
                                                        <Badge variant="outline">
                                                            #{entry.rank}
                                                        </Badge>
                                                        <span className="font-mono text-xs">
                                                            {entry.id}
                                                        </span>
                                                        {entry.id === utility?.winner ? (
                                                            <Badge variant="secondary"
                                                                   data-testid="goal-utility-winner">
                                                                best
                                                            </Badge>
                                                        ) : null}
                                                    </span>
                                                    <span className="text-muted-foreground">
                                                        utility {entry.utility ?? "unknown"}
                                                    </span>
                                                </li>
                                            ))}
                                        </ol>
                                    )}
                                    {utilityWithheld.length > 0 ? (
                                        <div className="mt-3 border-t pt-2"
                                             data-testid="goal-utility-withheld">
                                            <p className="text-xs font-medium text-muted-foreground">
                                                Not ranked
                                            </p>
                                            <ul className="mt-1 space-y-1 text-xs text-muted-foreground">
                                                {utilityWithheld.map((entry) => (
                                                    <li key={entry.id}>
                                                        <span className="font-mono">
                                                            {entry.id}
                                                        </span>
                                                        {" · "}
                                                        {entry.reason.replace(/_/g, " ")}
                                                    </li>
                                                ))}
                                            </ul>
                                        </div>
                                    ) : null}
                                </div>
                            ) : null}
                        </>
                    )}
                </CardContent>
            </Card>

            {/* Process-intrinsic checkpoint: a human sign-off step the
                role's process defines (any business — a quote, a claim
                decision, a contract). The run's owner or a supervisor
                resolves it. */}
            {pendingCheckpointHitl && (
                <Card className="mb-6 border-primary/50" data-testid="pending-checkpoint">
                    <CardHeader className="pb-2">
                        <CardTitle className="text-base">Checkpoint: human approval requested</CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-3">
                        {canActOnRun && (
                            <Textarea
                                placeholder="Note (optional) — recorded with your decision"
                                value={guidance}
                                onChange={(e) => setGuidance(e.target.value)}
                            />
                        )}
                        {canActOnRun && (
                            <div className="flex gap-2">
                                <Button size="sm" disabled={busy}
                                        onClick={() => void act(() => resolveCheckpoint(run.id, pendingCheckpointHitl, true, guidance), "Checkpoint approved — refreshing the run")}>
                                    <Check className="h-4 w-4" /> Approve
                                </Button>
                                <Button size="sm" variant="destructive" disabled={busy}
                                        onClick={() => void act(() => resolveCheckpoint(run.id, pendingCheckpointHitl, false, guidance), "Checkpoint rejected — refreshing the run")}>
                                    <X className="h-4 w-4" /> Reject
                                </Button>
                            </div>
                        )}
                    </CardContent>
                </Card>
            )}

            {/* Promotion evidence (§3.7B): advisory — a supervisor applies it
                per run with the mode switcher above, never automatic. */}
            {canSupervise && promotion && (
                <Card className="mb-6" data-testid="promotion-evidence">
                    <CardHeader className="pb-2">
                        <CardTitle className="text-base flex items-center gap-2">
                            <TrendingUp className="h-4 w-4" /> Promotion evidence —
                            recommends <Badge variant="outline">{promotion.recommendation}</Badge>
                        </CardTitle>
                    </CardHeader>
                    <CardContent>
                        <div className="grid sm:grid-cols-2 gap-4 text-sm">
                            {(["training", "shadow"] as const).map((mode) => {
                                const s = promotion.evidence[mode];
                                if (!s) return null;
                                return (
                                    <div key={mode} className="rounded-md border border-border p-3">
                                        <p className="font-medium mb-1 capitalize">{mode} runs</p>
                                        <p className="text-muted-foreground">
                                            {s.runs} runs · {Math.round(s.achieved_ratio * 100)}% achieved ·{" "}
                                            {s.interventions_per_run} interventions/run
                                        </p>
                                        <p className="text-xs text-muted-foreground mt-1">
                                            Promotion floor: ≥3 runs · ≥60% achieved · ≤1 intervention/run
                                        </p>
                                    </div>
                                );
                            })}
                        </div>
                    </CardContent>
                </Card>
            )}

            <div className="grid md:grid-cols-2 gap-6">
                <Card>
                    <CardHeader className="pb-2"><CardTitle className="text-base">Plan (advisory path)</CardTitle></CardHeader>
                    <CardContent>
                        {run.plan.length === 0 ? (
                            <p className="text-sm text-muted-foreground" data-testid="plan-empty">
                                No plan yet — the router decides the next step as the run advances.
                            </p>
                        ) : (
                        <ol className="space-y-2 text-sm">
                            {run.plan.map((step) => {
                                const stepWait = stepWaitConfiguration(step);
                                return (
                                    <li key={step.id} className="flex items-start gap-2">
                                        <span className="font-mono text-xs text-muted-foreground mt-0.5">
                                            {step.id === run.cursor ? "▸" : step.done ? "✓" : "·"}
                                        </span>
                                        <div className="min-w-0 flex-1">
                                            <span>
                                                <Badge variant="outline" className="mr-1.5 text-[10px]">
                                                    {STEP_KIND_LABEL[step.kind] ?? step.kind}
                                                </Badge>
                                                {step.title}
                                            </span>
                                            {!assignmentOwned && stepWait && (
                                                <div className="mt-2"
                                                     data-testid="plan-wait-conditions">
                                                    <WaitIdentifierList
                                                        config={stepWait}
                                                        title="Configured wait conditions"
                                                        testId={`plan-wait-conditions-${step.id}`}
                                                        eventLabel="Configured event"
                                                    />
                                                </div>
                                            )}
                                        </div>
                                    </li>
                                );
                            })}
                        </ol>
                        )}
                        <h3 className="text-sm font-medium mt-5 mb-2">Canvases produced</h3>
                        {canvases.length === 0 ? (
                            <p className="text-sm text-muted-foreground">None yet.</p>
                        ) : (
                            <ul className="space-y-1.5 text-sm">
                                {canvases.map((c) => (
                                    <li key={c.id}>
                                        <Link href={`/canvas/${c.id}`} className="inline-flex items-center gap-1.5 hover:underline">
                                            <FileText className="h-3.5 w-3.5" /> {c.name}
                                            <span className="text-muted-foreground">({c.canvas_type})</span>
                                        </Link>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </CardContent>
                </Card>

                <Card>
                    <CardHeader className="pb-2">
                        <CardTitle className="text-base">Decision log — the path taken</CardTitle>
                    </CardHeader>
                    <CardContent>
                        <ol className="space-y-3 text-sm" data-testid="decision-log">
                            {run.decision_log.length === 0 && (
                                <li className="text-muted-foreground">No decisions logged yet.</li>
                            )}
                            {run.decision_log.slice().reverse().map((d: DecisionEntry, i: number) => (
                                <li key={`${d.ts}-${i}`} className="border-l-2 pl-3 border-muted">
                                    <p className="text-xs text-muted-foreground">
                                        {d.ts} · {d.kind}{d.decision ? ` · ${d.decision}` : ""}
                                        {typeof d.confidence === "number" ? ` · ${Math.round(d.confidence * 100)}%` : ""}
                                    </p>
                                    {d.rationale && <p data-testid="decision-rationale">{d.rationale}</p>}
                                    {d.policy_review && (
                                        <PolicyReviewNotice review={d.policy_review} />
                                    )}
                                    {d.reviewer && (
                                        <p className="text-xs text-muted-foreground break-words"
                                           data-testid="decision-reviewer">
                                            reviewer: {d.reviewer}
                                        </p>
                                    )}
                                    {d.kind === "override" &&
                                        (d.guidance_scope === "goal" || d.guidance_scope === "global") && (
                                        <p className="text-xs text-muted-foreground"
                                           data-testid="decision-guidance-scope">
                                            Requested correction scope:{" "}
                                            {d.guidance_scope === "goal"
                                                ? "This goal only"
                                                : "All of this agent's work"}
                                        </p>
                                    )}
                                    {d.parameter_diff && Object.keys(d.parameter_diff).length > 0 && (
                                        <p className="break-words text-xs text-muted-foreground"
                                           data-testid="decision-parameter-diff">
                                            Applied parameters{" "}
                                            {Object.keys(d.parameter_diff).join(", ")}
                                        </p>
                                    )}
                                    {d.proposed_parameter_diff &&
                                        Object.keys(d.proposed_parameter_diff).length > 0 && (
                                        <p className="break-words text-xs text-muted-foreground"
                                           data-testid="decision-proposed-parameter-diff">
                                            Proposed parameters{" "}
                                            {Object.keys(d.proposed_parameter_diff).join(", ")}
                                        </p>
                                    )}
                                </li>
                            ))}
                        </ol>
                    </CardContent>
                </Card>
            </div>
        </div>
    );
}
