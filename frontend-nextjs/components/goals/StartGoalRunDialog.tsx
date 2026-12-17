import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Loader2, Rocket } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
    Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
    createGoal, createGoalRun, listGoals, Goal, SupervisionMode,
} from "@/lib/goal-run-api";
import { listAttachableAgents, AgentRegistryEntry } from "@/lib/canvas-api";

// Start-a-goal-run dialog — the missing first link of the journey
// (GOAL_RUN_ORCHESTRATION.md §6 Journey A). Before this, a run could only be
// created by hand-rolled HTTP with a goal_id nothing in the UI could produce
// or show. Now the person doing the work picks an existing goal or writes a
// new one, binds the role agent, and starts — the backend kicks off the first
// loop turn, so the run is working immediately (training mode holds that
// first decision for approval, by design).
//
// Business-type agnostic: "role" is the business function the run belongs to
// and is DERIVED from the business's own agents (their category), with free
// text for anything not yet configured. Sales/quoting is one instance;
// support, claims, recruiting, procurement are the same mechanism. Only
// supervisors may self-promote a run to `autonomous`.

export interface StartGoalRunDialogProps {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    /** Called with the new run id after a successful start. */
    onStarted: (runId: string) => void;
    /** team_lead+: unlocks `autonomous` and makes the role optional. */
    canSupervise?: boolean;
}

const MODE_HINT: Record<SupervisionMode, string> = {
    training: "every decision waits for approval",
    shadow: "decisions execute; guardrails pause for approval",
    autonomous: "runs alone; checkpoints still notify",
};

/** Modes a non-supervisor may pick (autonomous is a supervisor act). */
const MODES_FOR_MEMBER: SupervisionMode[] = ["training", "shadow"];

export default function StartGoalRunDialog({
    open, onOpenChange, onStarted, canSupervise = true,
}: StartGoalRunDialogProps) {
    const [goals, setGoals] = useState<Goal[]>([]);
    const [agents, setAgents] = useState<AgentRegistryEntry[]>([]);
    const [loading, setLoading] = useState(false);
    const [starting, setStarting] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const [goalMode, setGoalMode] = useState<"existing" | "new">("existing");
    const [goalId, setGoalId] = useState("");
    const [newTitle, setNewTitle] = useState("");
    const [newDescription, setNewDescription] = useState("");
    const [role, setRole] = useState("");
    const [agentId, setAgentId] = useState("");
    const [mode, setMode] = useState<SupervisionMode>("training");
    const [initialWaitEnabled, setInitialWaitEnabled] = useState(false);
    const [initialWaitEvent, setInitialWaitEvent] = useState("");
    const [initialWaitPairs, setInitialWaitPairs] = useState<
        Array<{ field: string; value: string }>
    >([{ field: "", value: "" }]);

    // Role suggestions come from the business's OWN configured agents — no
    // hardcoded industry list.
    const roleOptions = useMemo(() => {
        const seen = new Set<string>();
        const out: string[] = [];
        for (const a of agents) {
            const c = (a.category || "").trim();
            if (c && !seen.has(c.toLowerCase())) {
                seen.add(c.toLowerCase());
                out.push(c);
            }
        }
        return out.sort((a, b) => a.localeCompare(b));
    }, [agents]);

    const load = useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            const [goalRows, agentRows] = await Promise.all([
                listGoals({ includeTerminal: false }),
                listAttachableAgents().catch((): AgentRegistryEntry[] => []),
            ]);
            setGoals(goalRows);
            setAgents(agentRows);
            if (goalRows.length > 0 && !goalId) setGoalId(goalRows[0].id);
            if (goalRows.length === 0) setGoalMode("new");
        } catch (e: unknown) {
            setError(e instanceof Error ? e.message : "Failed to load goals");
        } finally {
            setLoading(false);
        }
    }, [goalId]);

    useEffect(() => {
        if (!open) return;
        setNewTitle("");
        setNewDescription("");
        setInitialWaitEnabled(false);
        setInitialWaitEvent("");
        setInitialWaitPairs([{ field: "", value: "" }]);
        void load();
        // Re-fetch each time the dialog opens; `load` reads goalId only to
        // avoid clobbering a selection, so it is intentionally not a dep loop.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [open]);

    // Picking an agent fills the role from what that agent IS in this
    // business (its category), unless the user already typed one.
    const handleAgentChange = useCallback((value: string) => {
        setAgentId(value);
        const agent = agents.find((a) => a.id === value);
        const implied = (agent?.category || "").trim();
        if (implied) setRole((current) => current.trim() ? current : implied);
    }, [agents]);

    const modeChoices = canSupervise
        ? (["training", "shadow", "autonomous"] as SupervisionMode[])
        : MODES_FOR_MEMBER;

    const initialWaitError = useMemo(() => {
        if (!canSupervise || !initialWaitEnabled) return null;
        const event = initialWaitEvent.trim();
        if (!event) return "Enter the exact event to wait for.";
        const normalizedEvent = event.toLowerCase();
        if (normalizedEvent === "timer" || normalizedEvent === "any"
            || /[*?]/.test(event)) {
            return "Timer, any, and wildcard events are not supported.";
        }
        if (initialWaitPairs.length === 0) {
            return "Add at least one event field to match.";
        }
        const seen = new Set<string>();
        for (const pair of initialWaitPairs) {
            const field = pair.field.trim();
            if (!field || !pair.value.trim()) {
                return "Every event field needs both a name and an exact value.";
            }
            if (seen.has(field)) {
                return `Duplicate event field: ${field}`;
            }
            seen.add(field);
        }
        return null;
    }, [canSupervise, initialWaitEnabled, initialWaitEvent, initialWaitPairs]);

    const canSubmit = !starting && !initialWaitError && (
        goalMode === "existing" ? Boolean(goalId) : newTitle.trim().length > 0)
        && (canSupervise || role.trim().length > 0);

    const handleStart = useCallback(async () => {
        if (!canSubmit) return;
        setStarting(true);
        setError(null);
        try {
            let gid = goalId;
            if (goalMode === "new") {
                const goal = await createGoal({
                    title: newTitle.trim(),
                    description: newDescription.trim(),
                });
                gid = goal.id;
            }
            const initialWait = canSupervise && initialWaitEnabled
                ? {
                    event: initialWaitEvent.trim(),
                    match_exact: initialWaitPairs.reduce<Record<string, string>>(
                        (exact, pair) => {
                            exact[pair.field.trim()] = pair.value;
                            return exact;
                        },
                        {},
                    ),
                }
                : undefined;
            const started = await createGoalRun({
                goal_id: gid,
                agent_id: agentId || undefined,
                role: role.trim() || undefined,
                supervision_mode: mode,
                ...(initialWait ? { initial_wait: initialWait } : {}),
            });
            onOpenChange(false);
            onStarted(started.id);
        } catch (e: unknown) {
            setError(e instanceof Error ? e.message : "Failed to start the run");
        } finally {
            setStarting(false);
        }
    }, [canSubmit, goalId, goalMode, newTitle, newDescription, agentId, role,
        mode, canSupervise, initialWaitEnabled, initialWaitEvent,
        initialWaitPairs, onOpenChange, onStarted]);

    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent className="max-h-[85vh] max-w-lg overflow-y-auto" id="start-goal-run">
                <DialogHeader>
                    <DialogTitle>Start a goal run</DialogTitle>
                    <DialogDescription>
                        Bind a role agent to a goal and let it work the goal across
                        steps and canvases. The run starts immediately; in training
                        mode its first decision waits for your approval.
                    </DialogDescription>
                </DialogHeader>

                <div className="space-y-4 py-2" data-testid="start-goal-run-dialog">
                    <div className="space-y-2">
                        <Label>Goal</Label>
                        <div className="flex gap-2">
                            <Button type="button" size="sm"
                                    variant={goalMode === "existing" ? "default" : "outline"}
                                    onClick={() => setGoalMode("existing")}
                                    disabled={goals.length === 0}>
                                Existing goal
                            </Button>
                            <Button type="button" size="sm"
                                    variant={goalMode === "new" ? "default" : "outline"}
                                    onClick={() => setGoalMode("new")}>
                                New goal
                            </Button>
                        </div>
                        {goalMode === "existing" ? (
                            loading ? (
                                <p className="text-sm text-muted-foreground flex items-center gap-2">
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading goals…
                                </p>
                            ) : (
                                <select
                                    aria-label="Goal"
                                    data-testid="goal-select"
                                    className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                                    value={goalId}
                                    onChange={(e) => setGoalId(e.target.value)}
                                >
                                    {goals.map((g) => (
                                        <option key={g.id} value={g.id}>{g.title}</option>
                                    ))}
                                </select>
                            )
                        ) : (
                            <div className="space-y-2">
                                <Input
                                    aria-label="New goal title"
                                    data-testid="new-goal-title"
                                    placeholder="e.g. Prepare a quote for the Acme lead"
                                    value={newTitle}
                                    onChange={(e) => setNewTitle(e.target.value)}
                                />
                                <Textarea
                                    aria-label="New goal description"
                                    placeholder="Optional — what does success look like?"
                                    value={newDescription}
                                    onChange={(e) => setNewDescription(e.target.value)}
                                />
                            </div>
                        )}
                    </div>

                    <div className="grid sm:grid-cols-2 gap-4">
                        <div className="space-y-2">
                            <Label htmlFor="gr-role">
                                Role{!canSupervise && <span className="text-destructive"> *</span>}
                            </Label>
                            <Input id="gr-role" data-testid="role-input"
                                   list="goal-run-role-options"
                                   placeholder="e.g. Sales, Support, Procurement"
                                   value={role}
                                   onChange={(e) => setRole(e.target.value)} />
                            <datalist id="goal-run-role-options">
                                {roleOptions.map((r) => <option key={r} value={r} />)}
                            </datalist>
                        </div>
                        <div className="space-y-2">
                            <Label htmlFor="gr-agent">Role agent</Label>
                            <select
                                id="gr-agent"
                                aria-label="Role agent"
                                data-testid="agent-select"
                                className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                                value={agentId}
                                onChange={(e) => handleAgentChange(e.target.value)}
                            >
                                <option value="">No agent (I&apos;ll work the canvases)</option>
                                {agents.map((a) => (
                                    <option key={a.id} value={a.id}>{a.name}</option>
                                ))}
                            </select>
                        </div>
                    </div>

                    <div className="space-y-2">
                        <Label htmlFor="gr-mode">Supervision mode</Label>
                        <select
                            id="gr-mode"
                            aria-label="Supervision mode"
                            data-testid="mode-select"
                            className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                            value={mode}
                            onChange={(e) => setMode(e.target.value as SupervisionMode)}
                        >
                            {modeChoices.map((m) => (
                                <option key={m} value={m}>{m} — {MODE_HINT[m]}</option>
                            ))}
                        </select>
                        {!canSupervise && (
                            <p className="text-xs text-muted-foreground">
                                Autonomous runs need a supervisor. Your run is seeded from
                                your role&apos;s approved playbooks.
                            </p>
                        )}
                    </div>

                    {canSupervise && (
                        <div className="space-y-3 rounded-md border border-input p-3"
                             data-testid="initial-wait-section">
                            <label className="flex items-center gap-2 text-sm font-medium">
                                <input
                                    type="checkbox"
                                    data-testid="initial-wait-enabled"
                                    aria-label="Wait for an event before starting"
                                    checked={initialWaitEnabled}
                                    onChange={(e) => setInitialWaitEnabled(e.target.checked)}
                                />
                                Wait for an exact event before starting
                            </label>
                            {initialWaitEnabled && (
                                <div className="space-y-3">
                                    <div className="space-y-2">
                                        <Label htmlFor="gr-initial-wait-event">Initial event</Label>
                                        <Input
                                            id="gr-initial-wait-event"
                                            data-testid="initial-wait-event"
                                            placeholder="e.g. email_reply"
                                            value={initialWaitEvent}
                                            onChange={(e) => setInitialWaitEvent(e.target.value)}
                                        />
                                    </div>
                                    <div className="space-y-2">
                                        <Label>Exact event field matches</Label>
                                        {initialWaitPairs.map((pair, index) => (
                                            <div key={index} className="flex flex-col gap-2 sm:flex-row sm:items-center">
                                                <Input
                                                    aria-label={`Event field ${index + 1}`}
                                                    data-testid={`initial-wait-field-${index}`}
                                                    placeholder="Field (e.g. from)"
                                                    value={pair.field}
                                                    onChange={(e) => setInitialWaitPairs((pairs) =>
                                                        pairs.map((p, i) => i === index
                                                            ? { ...p, field: e.target.value } : p))}
                                                />
                                                <Input
                                                    aria-label={`Exact value ${index + 1}`}
                                                    data-testid={`initial-wait-value-${index}`}
                                                    placeholder="Exact value"
                                                    value={pair.value}
                                                    onChange={(e) => setInitialWaitPairs((pairs) =>
                                                        pairs.map((p, i) => i === index
                                                            ? { ...p, value: e.target.value } : p))}
                                                />
                                                <Button
                                                    type="button"
                                                    size="sm"
                                                    variant="ghost"
                                                    data-testid={`initial-wait-remove-${index}`}
                                                    aria-label={`Remove field ${index + 1}`}
                                                    disabled={initialWaitPairs.length <= 1}
                                                    onClick={() => setInitialWaitPairs((pairs) =>
                                                        pairs.filter((_, i) => i !== index))}
                                                >
                                                    Remove
                                                </Button>
                                            </div>
                                        ))}
                                        <Button
                                            type="button"
                                            size="sm"
                                            variant="outline"
                                            data-testid="initial-wait-add-pair"
                                            onClick={() => setInitialWaitPairs((pairs) => [
                                                ...pairs, { field: "", value: "" },
                                            ])}
                                        >
                                            Add field
                                        </Button>
                                    </div>
                                    {initialWaitError && (
                                        <p role="alert" className="text-sm text-destructive"
                                           data-testid="initial-wait-error">
                                            {initialWaitError}
                                        </p>
                                    )}
                                </div>
                            )}
                        </div>
                    )}

                    {error && (
                        <p role="alert" className="text-sm text-destructive" data-testid="start-error">
                            {error}
                        </p>
                    )}
                </div>

                <DialogFooter>
                    <Button variant="ghost" onClick={() => onOpenChange(false)}
                            disabled={starting}>
                        Cancel
                    </Button>
                    <Button onClick={() => void handleStart()} disabled={!canSubmit}
                            data-testid="submit-start-run">
                        {starting ? <Loader2 className="h-4 w-4 animate-spin" />
                                  : <Rocket className="h-4 w-4" />}
                        Start run
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
