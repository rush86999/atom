import React, { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { apiClient } from "@/lib/api";
import { useWebSocket } from "@/hooks/useWebSocket";
import { newCreationOperationId } from "@/lib/agent-onboarding-api";
import { SkillReviewContext, SkillReviewIntent, reviewContext, sameReviewContext,
  loadSkillReview, rememberSkillReview, forgetSkillReview } from "@/lib/skill-review-ref";

/**
 * Auto-Dev Review Panel — the supervisor side of the agent evolution
 * harness (canvas TrainingPanel covers teaching; this covers FIXING):
 *
 * - Proposed fixes: Memento skill candidates + AlphaEvolver tool mutations
 *   generated when the agent's tool errors repeat. Approve/reject here;
 *   nothing auto-deploys (candidates stay pending until a human acts).
 * - Recent tool errors: aggregated from the structured signals the
   integration layer records on executions — WHICH tool keeps failing for
 *   this agent, before a proposed fix even exists.
 *
 * Self-fetching via GET /api/autodev/candidates?status=pending and
 * ?status=validated, plus GET /api/autodev/tool-errors. Pending items go
 * through /approve and /reject. A validated skill gets the separate explicit
 * typed /apply step only while its review binding still matches the current
 * material (apply_eligible === true); machine-validated or stale-binding
 * skills stay reviewable via approve/reject. The panel never runs the
 * proposed code.
 */

interface Candidate {
  kind: "skill" | "mutation";
  id: string;
  agent_id: string | null;
  name: string;
  description: string;
  failure: string;
  code: string;
  status: string;
  created_at: string | null;
  // Advisory review state from the list endpoint. Absent means "not reviewed"
  // / "not apply-eligible"; only an explicit true unlocks Apply.
  review_version?: string;
  code_complete?: boolean;
  apply_eligible?: boolean;
  reviewed?: boolean;
}

interface Guidance {
  id: string;
  agent_id: string;
  kind: string;
  title: string;
  detail: string;
  importance: number;
  timestamp: string | null;
}

interface ToolError {
  signature: string;
  count: number;
  last_error: string;
  last_seen: string;
}

/** Surface the backend's structured refusal instead of inventing success. */
function applyFailureMessage(error: any): string {
  const detail = error?.response?.data?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  const nested = detail?.error?.message;
  if (typeof nested === "string" && nested.trim()) return nested;
  if (typeof error?.message === "string" && error.message.trim()) {
    return `Apply failed: ${error.message}`;
  }
  return "Apply refused — reload and review the current snapshot.";
}

interface AutoDevReviewPanelProps {
  agentId?: string | null;
  /**
   * Optional display names keyed by the agent IDs already carried on each
   * candidate. The workspace-wide review list spans agents, so reviewers need
   * a name before approving or applying a skill. Missing names fall back to a
   * neutral label; the raw agent ID is never rendered.
   */
  agentNames?: Record<string, string | null | undefined>;
}

/** Reviewer-facing agent label: never leaks the opaque agent ID. */
function AgentName({
  agentId,
  agentNames,
}: {
  agentId: string | null;
  agentNames?: Record<string, string | null | undefined>;
}) {
  if (!agentId) return null;
  const name = agentNames?.[agentId]?.trim();
  return (
    <span
      className="text-xs text-muted-foreground"
      data-testid="autodev-agent-name"
    >
      Agent: {name || "Unnamed agent"}
    </span>
  );
}

export function AutoDevReviewPanel({
  agentId,
  agentNames,
}: AutoDevReviewPanelProps) {
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [validatedSkills, setValidatedSkills] = useState<Candidate[]>([]);
  const [toolErrors, setToolErrors] = useState<ToolError[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [applyingId, setApplyingId] = useState<string | null>(null);
  const [guidance, setGuidance] = useState<Guidance[]>([]);
  const [reviewCtx, setReviewCtx] = useState<SkillReviewContext | null>(null);
  const reviewCtxRef = useRef<SkillReviewContext | null>(null);
  const reviewLock = useRef(false);
  const [reviewBusy, setReviewBusy] = useState(false);
  const pendingReviewRef = useRef<SkillReviewIntent | null>(null);
  const [pendingReview, setPendingReview] = useState<SkillReviewIntent | null>(null);
  // Frames are read from the socket's `onMessage` listener rather than the
  // `lastMessage` state slot. That slot is ONE slot: a burst of frames inside a
  // single render commit produces one commit, so an effect keyed on it sees only
  // the newest frame — an `autodev_guidance` ping landing mid-burst never
  // triggered its reload. The in-flight guard keeps a burst of pings from
  // becoming one reload per frame.
  const { onMessage } = useWebSocket();
  const guidanceReloadInFlight = useRef(false);

  // The list endpoint is status-scoped (default pending). Approved-but-not-
  // applied skills are a separate status, so fetch both in the reviewer's
  // scope instead of treating approval as permission to apply.
  const candidateUrl = useCallback(
    (status: "pending" | "validated") => {
      const params = new URLSearchParams({ status });
      if (agentId) params.set("agent_id", agentId);
      return `/api/autodev/candidates?${params.toString()}`;
    },
    [agentId]
  );

  const load = useCallback(async (): Promise<boolean> => {
    setLoading(true);
    setError(null);
    try {
      const [pendingRes, approvedRes] = await Promise.all([
        apiClient.get<{
          data: { candidates: Candidate[]; count: number; review_context?: SkillReviewContext };
        }>(candidateUrl("pending")),
        apiClient.get<{
          data: { candidates: Candidate[]; count: number; review_context?: SkillReviewContext };
        }>(candidateUrl("validated")),
      ]);
      const pendingCtx = reviewContext(pendingRes.data?.data?.review_context);
      const approvedCtx = reviewContext(approvedRes.data?.data?.review_context);
      if (pendingCtx && approvedCtx && !sameReviewContext(pendingCtx, approvedCtx)) {
        throw new Error("Review account changed during read");
      }
      const ctx = sameReviewContext(pendingCtx, approvedCtx) ? pendingCtx : null;
      const remembered = ctx ? loadSkillReview(ctx) ??
        (sameReviewContext(reviewCtxRef.current, ctx) ? pendingReviewRef.current : null) : null;
      reviewCtxRef.current = ctx;
      setReviewCtx(ctx);
      pendingReviewRef.current = remembered;
      setPendingReview(remembered);
      if (remembered && !reviewLock.current) {
        setError("Decision confirmation unavailable. Check the original decision before another action.");
      }
      setCandidates(pendingRes.data?.data?.candidates ?? []);
      // Typed apply exists only for skill candidates; a validated tool
      // mutation keeps its own review lifecycle and gets no Apply button.
      setValidatedSkills(
        (approvedRes.data?.data?.candidates ?? []).filter(
          (c) => c.kind === "skill" && c.status === "validated"
        )
      );
      const g = await apiClient.get<{
        data: { guidance: Guidance[]; count: number };
      }>("/api/autodev/guidance");
      setGuidance(g.data?.data?.guidance ?? []);
      if (agentId) {
        const errRes = await apiClient.get<{
          data: { tool_errors: ToolError[]; count: number };
        }>(`/api/autodev/tool-errors?agent_id=${agentId}`);
        setToolErrors(errRes.data?.data?.tool_errors ?? []);
      } else {
        setToolErrors([]);
      }
      return true;
    } catch (e) {
      reviewCtxRef.current = null;
      setReviewCtx(null);
      setCandidates([]);
      setValidatedSkills([]);
      setError("Could not load Auto-Dev review data");
      return false;
    } finally {
      setLoading(false);
    }
  }, [agentId, candidateUrl]);

  useEffect(() => {
    load();
  }, [load]);

  // Live refresh: the backend pings `autodev_guidance` over the workspace
  // websocket when a tool-error pattern is detected or a fix is proposed.
  useEffect(() => onMessage((msg: any) => {
    if (msg?.type !== "autodev_guidance") return;
    if (guidanceReloadInFlight.current) return;
    guidanceReloadInFlight.current = true;
    void Promise.resolve(load()).finally(() => {
      guidanceReloadInFlight.current = false;
    });
  }), [onMessage, load]);

  const sendSkillReview = async (intent: SkillReviewIntent, ctx: SkillReviewContext, reconcile = false) => {
    if (reviewLock.current) return;
    reviewLock.current = true;
    setReviewBusy(true);
    setError(null);
    setNotice(null);
    try {
      const params = new URLSearchParams({ operation_id: intent.operationId,
        expected_review_version: intent.version });
      const response = await apiClient.post(
        `/api/autodev/skills/${encodeURIComponent(intent.candidateId)}/${intent.action}?${params}`,
        undefined, { retry: false });
      const data = response?.data?.data ?? response?.data;
      if (response?.data?.success === false || data?.id !== intent.candidateId ||
          data?.operation_id !== intent.operationId || typeof data?.audit_id !== "string" || !data.audit_id ||
          data?.reviewed_version !== intent.version || data?.verification?.status !== "verified" ||
          data?.verification?.effect !== "committed" ||
          data?.status !== (intent.action === "approve" ? "validated" : "rejected")) {
        throw new Error("Review receipt did not verify");
      }
      forgetSkillReview(ctx, intent.operationId);
      if (!sameReviewContext(reviewCtxRef.current, ctx)) return;
      pendingReviewRef.current = null;
      setPendingReview(null);
      const refreshed = await load();
      if (refreshed) setNotice(reconcile ? "Original review decision confirmed." :
        intent.action === "approve" ? "Approved." : "Rejected.");
      else setError("The decision was verified, but the current list could not be refreshed. Reload to check it.");
    } catch (error: any) {
      if (!sameReviewContext(reviewCtxRef.current, ctx)) return;
      const detail = error?.response?.data?.detail;
      if (detail?.verification?.effect === "none") {
        forgetSkillReview(ctx, intent.operationId);
        pendingReviewRef.current = null;
        setPendingReview(null);
        await load();
        setError("The decision was refused; nothing changed. Review the current proposal before deciding.");
      } else {
        await load();
        setError("Decision confirmation unavailable. Check the original decision before another action.");
      }
    } finally {
      reviewLock.current = false;
      setReviewBusy(false);
    }
  };

  const act = async (candidate: Candidate, action: "approve" | "reject") => {
    if (candidate.kind === "mutation") {
      setNotice(null);
      try {
        await apiClient.post(`/api/autodev/mutations/${candidate.id}/${action}`);
        setNotice(action === "approve" ? "Approved." : "Rejected.");
        await load();
      } catch { setError("Action failed — try again"); }
      return;
    }
    if (reviewLock.current || pendingReviewRef.current) return;
    const ctx = reviewCtxRef.current;
    if (!ctx || !candidate.review_version || candidate.code_complete !== true) {
      setError("Refresh to load the complete current proposal before deciding.");
      return;
    }
    // Reuse the existing opaque client-operation nonce generator. This does
    // not invoke an agent-creation request or grant any authority.
    const intent: SkillReviewIntent = { candidateId: candidate.id, action,
      version: candidate.review_version,
      operationId: `reviewed-skill-decision:${newCreationOperationId()}` };
    if (!rememberSkillReview(ctx, intent)) {
      setError("This browser could not retain the decision reference. No decision was sent.");
      return;
    }
    pendingReviewRef.current = intent;
    setPendingReview(intent);
    await sendSkillReview(intent, ctx);
  };

  const reviewInfoMissing = (candidate: Candidate) => candidate.kind === "skill" &&
    (!reviewCtx || !candidate.review_version || candidate.code_complete !== true);
  const reviewDisabled = (candidate: Candidate) => candidate.kind === "skill" &&
    (reviewBusy || !!pendingReview || reviewInfoMissing(candidate));
  const reviewInfoHint = (candidate: Candidate) => reviewInfoMissing(candidate) ? (
    <p className="text-sm text-muted-foreground">Refresh to load the complete current proposal before deciding.</p>
  ) : null;

  // Explicit typed application, separate from approval. The backend writes
  // prompt instructions only; generated code stays review-only and is never
  // executed or used to widen this agent's authority.
  const applyReviewedSkill = async (id: string) => {
    setNotice(null);
    setError(null);
    setApplyingId(id);
    let failure: string | null = null;
    let success =
      "Reviewed skill applied as a typed prompt skill. Proposed code was not executed.";
    try {
      const res = await apiClient.post<{
        data?: { already_applied?: boolean };
      }>(`/api/autodev/skills/${id}/apply`);
      if (res.data?.data?.already_applied) {
        success = "This reviewed skill was already applied — no changes were made.";
      }
    } catch (e) {
      failure = applyFailureMessage(e);
    }

    // Always re-read the server state after an attempt. Never move the card
    // optimistically: a refusal may leave it approved, a success may promote it.
    const refreshed = await load();
    setApplyingId(null);
    if (failure) {
      setError(failure);
    } else if (refreshed) {
      setNotice(success);
    } else {
      setError(
        "The apply request finished, but the review list could not be refreshed. Reload to confirm."
      );
    }
  };

  return (
    <div className="space-y-4" data-testid="autodev-review-panel">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-lg font-semibold">Auto-Dev Fixes</h3>
          <p className="text-sm text-muted-foreground">
            Fixes your agents&apos; evolution harness proposed from repeated tool
            failures. Approval records your review; applying a reviewed skill is
            a separate explicit step. Proposed code is never executed.
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={load}>
          Refresh
        </Button>
      </div>

      {error && <p className="text-sm text-red-600">{error}</p>}
      {notice && <p className="text-sm text-green-700">{notice}</p>}
      {pendingReview && (
        <div className="rounded border p-3 text-sm">
          <p>Check the original review before making another decision.</p>
          <Button variant="outline" size="sm" disabled={reviewBusy || !reviewCtx}
            onClick={() => { if (reviewCtx) void sendSkillReview(pendingReview, reviewCtx, true); }}>
            {reviewBusy ? "Checking…" : "Check original decision"}
          </Button>
        </div>
      )}
      {loading && <p className="text-sm text-muted-foreground">Loading…</p>}

      {/* Guidance — tool-error patterns and proposal notices */}
      {guidance.length > 0 && (
        <div className="space-y-2" data-testid="autodev-guidance">
          {guidance.slice(0, 5).map((g) => (
            <div
              key={g.id}
              className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm dark:border-amber-800 dark:bg-amber-950"
            >
              <span className="font-medium">{g.title}</span>
              {g.detail && (
                <p className="text-xs text-muted-foreground mt-1">{g.detail}</p>
              )}
              <p className="text-xs text-muted-foreground mt-1">
                Review proposed fixes below.
              </p>
            </div>
          ))}
        </div>
      )}

      {/* Proposed fixes */}
      <div className="space-y-2">
        {candidates.length === 0 && !loading && (
          <p className="text-sm text-muted-foreground">
            No pending fixes. When a tool of yours fails repeatedly, a fix
            proposal will appear here for your review.
          </p>
        )}
        {candidates.map((c) => (
          <div key={c.id} className="rounded-md border p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <Badge variant={c.kind === "mutation" ? "default" : "secondary"}>
                  {c.kind === "mutation" ? "Tool fix" : "New skill"}
                </Badge>
                <span className="min-w-0 break-words font-medium">{c.name}</span>
                {c.kind === "skill" && (
                  <AgentName agentId={c.agent_id} agentNames={agentNames} />
                )}
              </div>
              <div className="flex gap-2">
                <Button size="sm" disabled={reviewDisabled(c)} onClick={() => act(c, "approve")}>
                  Approve
                </Button>
                <Button size="sm" variant="outline" disabled={reviewDisabled(c)} onClick={() => act(c, "reject")}>
                  Reject
                </Button>
              </div>
            </div>
            {reviewInfoHint(c)}
            {c.failure && (
              <p className="text-sm text-muted-foreground">Failing with: {c.failure}</p>
            )}
            {c.code && (
              <div>
                <button
                  className="text-xs text-muted-foreground underline"
                  onClick={() => setExpanded(expanded === c.id ? null : c.id)}
                >
                  {expanded === c.id ? "Hide proposed code" : "Show proposed code"}
                </button>
                {expanded === c.id && (
                  <pre className="mt-2 max-h-64 overflow-auto rounded bg-muted p-2 text-xs">
                    {c.code}
                  </pre>
                )}
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Validated skills — review state decides whether Apply is offered */}
      {validatedSkills.length > 0 && (
        <div
          className="space-y-2"
          data-testid="autodev-approved-skills"
          aria-label="Validated skills awaiting review or apply"
        >
          <h4 className="text-sm font-semibold">Validated skills</h4>
          <p className="text-xs text-muted-foreground">
            Validation is not review. Apply appears only while a review of this
            exact snapshot is still current; otherwise approve or reject the
            material. Applying installs the prompt instructions only — proposed
            code is never executed.
          </p>
          {validatedSkills.map((c) => {
            const canApply =
              c.status === "validated" && c.apply_eligible === true;
            return (
              <div
                key={c.id}
                className="rounded-md border border-green-300 bg-green-50 p-3 space-y-2 dark:border-green-800 dark:bg-green-950"
                data-testid={`autodev-approved-skill-${c.id}`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <Badge variant="secondary">
                      {canApply ? "Reviewed skill" : "Needs review"}
                    </Badge>
                    <span className="min-w-0 break-words font-medium">{c.name}</span>
                    {c.kind === "skill" && (
                      <AgentName agentId={c.agent_id} agentNames={agentNames} />
                    )}
                  </div>
                  <div className="flex gap-2">
                    {canApply ? (
                      <Button
                        size="sm"
                        onClick={() => applyReviewedSkill(c.id)}
                        disabled={applyingId !== null || !!pendingReview || reviewBusy}
                      >
                        {applyingId === c.id ? "Applying…" : "Apply"}
                      </Button>
                    ) : (
                      <>
                        <Button
                          size="sm"
                          disabled={reviewDisabled(c)} onClick={() => act(c, "approve")}
                        >
                          Approve
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={reviewDisabled(c)} onClick={() => act(c, "reject")}
                        >
                          Reject
                        </Button>
                      </>
                    )}
                  </div>
                </div>
                {reviewInfoHint(c)}
                {c.description && (
                  <p className="text-sm text-muted-foreground">{c.description}</p>
                )}
                {c.failure && (
                  <p className="text-sm text-muted-foreground">
                    Failing with: {c.failure}
                  </p>
                )}
                {c.code && (
                  <div>
                    <button
                      className="text-xs text-muted-foreground underline"
                      onClick={() => setExpanded(expanded === c.id ? null : c.id)}
                    >
                      {expanded === c.id ? "Hide proposed code" : "Show proposed code"}
                    </button>
                    {expanded === c.id && (
                      <pre className="mt-2 max-h-64 overflow-auto rounded bg-muted p-2 text-xs">
                        {c.code}
                      </pre>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Recent tool errors */}
      {agentId && toolErrors.length > 0 && (
        <div className="space-y-2">
          <h4 className="text-sm font-semibold">Recent tool errors</h4>
          {toolErrors.map((e) => (
            <div key={e.signature} className="rounded-md border p-2 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono">{e.signature}</span>
                <Badge variant="destructive">{e.count}×</Badge>
              </div>
              {e.last_error && (
                <p className="text-xs text-muted-foreground mt-1">{e.last_error}</p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default AutoDevReviewPanel;
