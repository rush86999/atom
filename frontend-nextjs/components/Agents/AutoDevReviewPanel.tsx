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
 * Self-fetching via GET /api/autodev/candidates?status=pending,
 * ?status=validated and ?status=promoted, plus GET /api/autodev/tool-errors.
 * Pending items go through /approve and /reject. A validated skill gets the
 * separate explicit typed /apply step only while its review binding still
 * matches the current material (apply_eligible === true); machine-validated or
 * stale-binding skills stay reviewable via approve/reject. An applied
 * (promoted) skill with replacement_eligible === true may draft a correction
 * through /replacement; its current instructions stay active until a separate
 * approve and apply, and the promoted read is optional so older backends never
 * hide the rest of the panel. The panel never runs the proposed code.
 */

type ApplicabilityDimension = { name: string; values: string[] };

interface ApplicabilitySummary {
  state: "usable" | "unavailable";
  subject_required: boolean;
  // The backend sends canonical dimension names. Accept the object-map form
  // and the named-entry form so this display layer never re-validates values.
  dimensions: Record<string, string[]> | ApplicabilityDimension[];
}

function summaryDimensions(
  summary: ApplicabilitySummary
): ApplicabilityDimension[] {
  const dimensions = summary.dimensions;
  return Array.isArray(dimensions)
    ? dimensions
    : Object.entries(dimensions).map(([name, values]) => ({ name, values }));
}

// The scope edit endpoint accepts lesson dimensions only. Never send a hidden
// subject or any other dimension through this editor.
const SCOPE_DIMENSION_NAMES = ["difficulty", "category", "domain"] as const;
type ScopeDimensionName = (typeof SCOPE_DIMENSION_NAMES)[number];
type ScopeDimensions = Partial<Record<ScopeDimensionName, string[]>>;
type ScopeDraft = Record<ScopeDimensionName, string>;

function isScopeDimensionName(name: string): name is ScopeDimensionName {
  return (SCOPE_DIMENSION_NAMES as readonly string[]).includes(name);
}

function scopeDimensionsFromSummary(
  summary?: ApplicabilitySummary
): ScopeDimensions {
  const result: ScopeDimensions = {};
  if (!summary || summary.state !== "usable" || summary.subject_required) {
    return result;
  }
  for (const { name, values } of summaryDimensions(summary)) {
    if (!isScopeDimensionName(name)) continue;
    const cleaned = values.map((value) => value.trim()).filter(Boolean);
    if (cleaned.length > 0) result[name] = Array.from(new Set(cleaned));
  }
  return result;
}

function scopeDraftFrom(dimensions: ScopeDimensions): ScopeDraft {
  return {
    difficulty: (dimensions.difficulty ?? []).join(", "),
    category: (dimensions.category ?? []).join(", "),
    domain: (dimensions.domain ?? []).join(", "),
  };
}

function scopeDimensionsFromDraft(draft: ScopeDraft): ScopeDimensions {
  const result: ScopeDimensions = {};
  for (const name of SCOPE_DIMENSION_NAMES) {
    const values = Array.from(
      new Set(
        draft[name]
          .split(/[,\n]/)
          .map((value) => value.trim())
          .filter(Boolean)
      )
    );
    if (values.length > 0) result[name] = values;
  }
  return result;
}

function hasScopeDimensions(dimensions: ScopeDimensions): boolean {
  return SCOPE_DIMENSION_NAMES.some(
    (name) => (dimensions[name]?.length ?? 0) > 0
  );
}

/**
 * A hidden subject cannot be preserved by a dimension-only edit, so an
 * unusable or subject-bound summary has no edit control. A legacy candidate
 * with no recorded summary has no hidden subject and may receive a scope.
 */
function scopeIsEditable(candidate: Candidate): boolean {
  if (candidate.kind !== "skill") return false;
  const summary = candidate.applicability_summary;
  if (!summary) return true;
  return summary.state === "usable" && !summary.subject_required;
}

interface ScopeUpdateIntent {
  candidateId: string;
  version: string;
  operationId: string;
  dimensions: ScopeDimensions;
}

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
  // Server-normalized scope from failure_pattern.applicability. Omitted when
  // no scope was recorded; a present summary is already validated by the
  // backend parser and must not be parsed again here.
  applicability_summary?: ApplicabilitySummary;
  // Present on applied/promoted prompt lessons. The current instructions stay
  // active while a reviewer drafts a replacement.
  instructions?: string | null;
  // Only an explicit true unlocks replacement drafting on a promoted skill.
  replacement_eligible?: boolean;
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

/** Replacement failures stay visible without discarding the other panels. */
function replacementFailureMessage(error: any): string {
  const detail = error?.response?.data?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  const nested = detail?.error?.message;
  if (typeof nested === "string" && nested.trim()) return nested;
  return "Replacement confirmation unavailable. Check the current applied lesson before retrying.";
}

interface AutoDevReviewPanelProps {
  agentId?: string | null;
  /**
   * Optional display names keyed by the candidate's own agent ID. These names
   * describe agent identities only; reviewed business subjects are a separate
   * namespace and are never looked up here. Missing names fall back to a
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

/** Compact reviewed scope. The server never sends the opaque subject ID. */
function ReviewedScopeLine({ candidate }: { candidate: Candidate }) {
  const summary = candidate.applicability_summary;
  if (!summary) {
    return (
      <div data-testid="autodev-scope" data-scope-state="absent">
        <p
          className="text-xs text-muted-foreground"
          data-testid="autodev-scope-absent"
        >
          Reviewed scope not recorded.
        </p>
      </div>
    );
  }
  if (summary.state !== "usable") {
    return (
      <div data-testid="autodev-scope" data-scope-state="unavailable">
        <p
          className="text-xs text-muted-foreground"
          data-testid="autodev-scope-unavailable"
        >
          Reviewed scope unavailable — specific record required.
        </p>
      </div>
    );
  }

  const dimensions = summaryDimensions(summary);

  return (
    <div
      className="flex min-w-0 flex-wrap items-center gap-2 text-xs text-muted-foreground"
      data-testid="autodev-scope"
      data-scope-state={summary.subject_required ? "subject-unavailable" : "usable"}
    >
      {summary.subject_required ? (
        <span data-testid="autodev-scope-subject-unavailable">
          Specific record required — identity label unavailable.
        </span>
      ) : (
        <span>Allowed task scope:</span>
      )}
      {dimensions.map(({ name, values }) => (
        <Badge key={name} variant="secondary">
          {name}: {values.join(", ")}
        </Badge>
      ))}
    </div>
  );
}

/** Small explicit editor for the lesson dimensions a reviewer may change. */
function ScopeEditor({
  candidate,
  busy,
  onSave,
  onCancel,
}: {
  candidate: Candidate;
  busy: boolean;
  onSave: (dimensions: ScopeDimensions) => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState<ScopeDraft>(() =>
    scopeDraftFrom(scopeDimensionsFromSummary(candidate.applicability_summary))
  );
  const dimensions = scopeDimensionsFromDraft(draft);
  const valid = hasScopeDimensions(dimensions);

  return (
    <div
      className="rounded border p-2 space-y-2"
      data-testid="autodev-scope-editor"
    >
      <div data-testid={`autodev-scope-editor-${candidate.id}`}>
        <p className="text-xs text-muted-foreground">
          Changing the task scope requires reviewing this proposal again.
        </p>
        <div className="mt-2 space-y-2">
          {SCOPE_DIMENSION_NAMES.map((name) => (
            <label key={name} className="flex flex-col gap-1 text-xs">
              <span className="capitalize">{name}</span>
              <input
                className="rounded border bg-transparent px-2 py-1 text-sm"
                aria-label={name}
                data-testid={`autodev-scope-${name}`}
                name={name}
                value={draft[name]}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    [name]: event.target.value,
                  }))
                }
                placeholder="Comma-separated values"
                disabled={busy}
              />
            </label>
          ))}
        </div>
        {!valid && (
          <p className="mt-2 text-xs text-red-600">
            Enter at least one scope value.
          </p>
        )}
        <div className="mt-2 flex gap-2">
          <Button
            size="sm"
            disabled={busy || !valid}
            onClick={() => onSave(dimensions)}
            data-testid="autodev-scope-save"
          >
            Save scope
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={onCancel}
            data-testid="autodev-scope-cancel"
          >
            Cancel
          </Button>
        </div>
      </div>
    </div>
  );
}

/** Editorial draft for an applied lesson; it never approves or applies. */
function ReplacementEditor({
  candidate,
  busy,
  enabled,
  onSubmit,
  onCancel,
}: {
  candidate: Candidate;
  busy: boolean;
  enabled: boolean;
  onSubmit: (instructions: string) => void;
  onCancel: () => void;
}) {
  const [instructions, setInstructions] = useState("");
  const valid = instructions.trim().length > 0;

  return (
    <div
      className="rounded border bg-background/60 p-2 space-y-2"
      data-testid="autodev-replacement-editor"
    >
      <p className="text-xs text-muted-foreground">
        Submitting here only drafts a replacement. A separate approve and apply
        is required; the current instructions stay active and nothing is
        approved or applied automatically.
      </p>
      <label className="flex flex-col gap-1 text-xs">
        <span>Corrected instructions</span>
        <textarea
          className="min-h-24 rounded border bg-transparent px-2 py-1 text-sm"
          aria-label="Corrected instructions"
          data-testid={`autodev-replacement-input-${candidate.id}`}
          value={instructions}
          onChange={(event) => setInstructions(event.target.value)}
          placeholder="Describe the corrected lesson instructions"
          disabled={busy || !enabled}
        />
      </label>
      {!valid && (
        <p className="text-xs text-red-600">
          Enter corrected instructions to draft a replacement.
        </p>
      )}
      {!enabled && (
        <p className="text-xs text-muted-foreground">
          Refresh to load the current applied lesson before drafting a
          replacement.
        </p>
      )}
      <div className="flex gap-2">
        <Button
          size="sm"
          disabled={busy || !enabled || !valid}
          onClick={() => onSubmit(instructions)}
          data-testid="autodev-replacement-submit"
        >
          Draft replacement
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={onCancel}
          data-testid="autodev-replacement-cancel"
        >
          Cancel
        </Button>
      </div>
    </div>
  );
}

export function AutoDevReviewPanel({
  agentId,
  agentNames,
}: AutoDevReviewPanelProps) {
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [validatedSkills, setValidatedSkills] = useState<Candidate[]>([]);
  const [promotedSkills, setPromotedSkills] = useState<Candidate[]>([]);
  const [promotedUnavailable, setPromotedUnavailable] = useState(false);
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
  const pendingScopeUpdateRef = useRef<ScopeUpdateIntent | null>(null);
  const [pendingScopeUpdate, setPendingScopeUpdate] =
    useState<ScopeUpdateIntent | null>(null);
  const [editingScopeId, setEditingScopeId] = useState<string | null>(null);
  const [editingReplacementId, setEditingReplacementId] = useState<string | null>(null);
  const [replacingId, setReplacingId] = useState<string | null>(null);
  // Replacement operation identity is content-addressed per candidate: an
  // explicit retry of the same draft reuses the original operation, while a
  // changed draft gets a new one.
  const replacementOpsRef = useRef<
    Record<string, { instructions: string; operationId: string }>
  >({});
  // Frames are read from the socket's `onMessage` listener rather than the
  // `lastMessage` state slot. That slot is ONE slot: a burst of frames inside a
  // single render commit produces one commit, so an effect keyed on it sees only
  // the newest frame — an `autodev_guidance` ping landing mid-burst never
  // triggered its reload. The in-flight guard keeps a burst of pings from
  // becoming one reload per frame.
  const { onMessage } = useWebSocket();
  const guidanceReloadInFlight = useRef(false);

  // The list endpoint is status-scoped (default pending). Approved-but-not-
  // applied skills and applied/promoted prompt lessons are separate statuses,
  // so fetch each in the reviewer's scope instead of treating approval as
  // permission to apply.
  const candidateUrl = useCallback(
    (status: "pending" | "validated" | "promoted") => {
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
      if (!sameReviewContext(reviewCtxRef.current, ctx)) {
        // A scope-update replay is only meaningful inside the reviewer context
        // in which it was sent.
        pendingScopeUpdateRef.current = null;
        setPendingScopeUpdate(null);
        setEditingScopeId(null);
        replacementOpsRef.current = {};
        setEditingReplacementId(null);
      }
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
      // Applied lesson replacement drafting is optional: an older backend may
      // not expose status=promoted. That read must never hide the pending or
      // validated panels, so its failure is contained here.
      let promotedRows: Candidate[] | null = null;
      try {
        const promotedRes = await apiClient.get<{
          data: { candidates: Candidate[]; count: number; review_context?: SkillReviewContext };
        }>(candidateUrl("promoted"));
        const promotedCtx = reviewContext(promotedRes.data?.data?.review_context);
        if (ctx && promotedCtx && !sameReviewContext(promotedCtx, ctx)) {
          promotedRows = null;
        } else {
          promotedRows = (promotedRes.data?.data?.candidates ?? []).filter(
            (c) =>
              c.kind === "skill" &&
              c.status === "promoted" &&
              c.replacement_eligible === true
          );
        }
      } catch {
        promotedRows = null;
      }
      if (promotedRows) {
        setPromotedSkills(promotedRows);
        setPromotedUnavailable(false);
      } else {
        // Keep any rows already on screen while making the unavailable read
        // explicit; the rest of the panel remains fully usable.
        setPromotedUnavailable(true);
      }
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

  const sendScopeUpdate = async (
    intent: ScopeUpdateIntent,
    ctx: SkillReviewContext,
    reconcile = false
  ) => {
    if (reviewLock.current) return;
    reviewLock.current = true;
    setReviewBusy(true);
    setError(null);
    setNotice(null);
    try {
      const params = new URLSearchParams({
        operation_id: intent.operationId,
        expected_review_version: intent.version,
      });
      const response = await apiClient.put(
        `/api/autodev/skills/${encodeURIComponent(intent.candidateId)}/applicability?${params}`,
        {
          schema: "atom-reviewed-applicability-1",
          dimensions: intent.dimensions,
        },
        { retry: false }
      );
      const data = response?.data?.data ?? response?.data;
      if (
        response?.data?.success === false ||
        data?.id !== intent.candidateId ||
        data?.operation_id !== intent.operationId ||
        !String(data?.operation_id).startsWith("reviewed-skill-decision:") ||
        typeof data?.audit_id !== "string" ||
        !data.audit_id ||
        data?.reviewed_version !== intent.version ||
        data?.verification?.status !== "verified" ||
        data?.verification?.effect !== "committed" ||
        data?.status !== "pending"
      ) {
        throw new Error("Scope update receipt did not verify");
      }
      if (!sameReviewContext(reviewCtxRef.current, ctx)) return;
      pendingScopeUpdateRef.current = null;
      setPendingScopeUpdate(null);
      const refreshed = await load();
      if (refreshed) {
        setNotice(
          reconcile
            ? "Original scope update confirmed. Review this proposal again."
            : "Scope saved. Review this proposal again before approving or applying."
        );
      } else {
        setError(
          "The scope update was verified, but the current list could not be refreshed. Reload to check it."
        );
      }
    } catch (error: any) {
      if (!sameReviewContext(reviewCtxRef.current, ctx)) return;
      const detail = error?.response?.data?.detail;
      if (detail?.verification?.effect === "none") {
        pendingScopeUpdateRef.current = null;
        setPendingScopeUpdate(null);
        await load();
        setError(
          "The scope update was refused; nothing changed. Review the current proposal before editing again."
        );
      } else {
        // Keep the exact pending operation (context, key and payload) for an
        // explicit replay. Never retry an unconfirmed update silently.
        await load();
        setError(
          "Scope update confirmation unavailable. Check the original scope update before another action."
        );
      }
    } finally {
      reviewLock.current = false;
      setReviewBusy(false);
    }
  };

  const saveScope = async (
    candidate: Candidate,
    dimensions: ScopeDimensions
  ) => {
    if (
      reviewLock.current ||
      pendingReviewRef.current ||
      pendingScopeUpdateRef.current
    ) {
      return;
    }
    const ctx = reviewCtxRef.current;
    if (!ctx || !candidate.review_version || !scopeIsEditable(candidate)) {
      setError(
        "Refresh to load the current proposal scope before editing it."
      );
      return;
    }
    if (!hasScopeDimensions(dimensions)) {
      setError("Enter at least one scope value.");
      return;
    }
    const intent: ScopeUpdateIntent = {
      candidateId: candidate.id,
      version: candidate.review_version,
      operationId: `reviewed-skill-decision:${newCreationOperationId()}`,
      dimensions,
    };
    pendingScopeUpdateRef.current = intent;
    setPendingScopeUpdate(intent);
    setEditingScopeId(null);
    await sendScopeUpdate(intent, ctx);
  };

  // Drafting a correction for an applied prompt lesson is deliberately not an
  // approval or an application. The backend keeps the current instructions
  // active and a separate approve + apply remains required.
  const draftReplacement = async (
    candidate: Candidate,
    instructions: string
  ) => {
    if (
      reviewLock.current ||
      pendingReviewRef.current ||
      pendingScopeUpdateRef.current
    ) {
      return;
    }
    const ctx = reviewCtxRef.current;
    const trimmed = instructions.trim();
    if (!ctx || !candidate.review_version) {
      setError(
        "Refresh to load the current applied lesson before drafting a replacement."
      );
      return;
    }
    if (!trimmed) {
      setError("Enter corrected instructions before drafting a replacement.");
      return;
    }
    setError(null);
    setNotice(null);
    setReplacingId(candidate.id);
    const previous = replacementOpsRef.current[candidate.id];
    const operationId =
      previous && previous.instructions === trimmed
        ? previous.operationId
        : `reviewed-skill-replacement:${newCreationOperationId()}`;
    // Retrying the same content must reuse the original operation even after
    // an unverified response; changing the content intentionally gets a new
    // identity.
    replacementOpsRef.current[candidate.id] = {
      instructions: trimmed,
      operationId,
    };
    try {
      const response = await apiClient.post(
        `/api/autodev/skills/${encodeURIComponent(candidate.id)}/replacement`,
        {
          instructions: trimmed,
          expected_review_version: candidate.review_version,
          operation_id: operationId,
        },
        { retry: false }
      );
      const data = response?.data?.data ?? response?.data;
      if (
        response?.data?.success === false ||
        data?.candidate_id !== candidate.id ||
        data?.verification !== "verified"
      ) {
        // Keep the editor, the applied lesson panel and the operation identity
        // so the reviewer can retry the same draft idempotently.
        setError(
          "Replacement was not verified; nothing changed. Check the current applied lesson before retrying."
        );
        return;
      }
      delete replacementOpsRef.current[candidate.id];
      setEditingReplacementId(null);
      const refreshed = await load();
      if (refreshed) {
        setNotice(
          "Replacement drafted. The current instructions are still active; a separate approve and apply is required."
        );
      } else {
        setError(
          "The replacement was verified, but the current list could not be refreshed. Reload to check it."
        );
      }
    } catch (error: any) {
      // Do not reload here: an unverified or failed draft must not clear or
      // hide the existing review panels.
      setError(replacementFailureMessage(error));
    } finally {
      setReplacingId(null);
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
    if (reviewLock.current || pendingReviewRef.current || pendingScopeUpdateRef.current) return;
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
    (reviewBusy || !!pendingReview || !!pendingScopeUpdate || reviewInfoMissing(candidate));
  const reviewInfoHint = (candidate: Candidate) => reviewInfoMissing(candidate) ? (
    <p className="text-sm text-muted-foreground">Refresh to load the complete current proposal before deciding.</p>
  ) : null;

  // Explicit typed application, separate from approval. The backend writes
  // prompt instructions only; generated code stays review-only and is never
  // executed or used to widen this agent's authority.
  const applyReviewedSkill = async (id: string) => {
    if (reviewLock.current || pendingReviewRef.current || pendingScopeUpdateRef.current) {
      return;
    }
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

  const scopeControls = (candidate: Candidate) => {
    if (!scopeIsEditable(candidate)) return null;
    if (editingScopeId === candidate.id) {
      return (
        <ScopeEditor
          key={`${candidate.id}:${candidate.review_version ?? ""}`}
          candidate={candidate}
          busy={reviewBusy || !!pendingReview || !!pendingScopeUpdate}
          onSave={(dimensions) => void saveScope(candidate, dimensions)}
          onCancel={() => setEditingScopeId(null)}
        />
      );
    }
    return (
      <div>
        <Button
          variant="outline"
          size="sm"
          data-testid={`autodev-scope-edit-${candidate.id}`}
          disabled={reviewBusy || !!pendingReview || !!pendingScopeUpdate}
          onClick={() => {
            setError(null);
            setNotice(null);
            setEditingScopeId(candidate.id);
          }}
        >
          Edit scope
        </Button>
      </div>
    );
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
      {pendingScopeUpdate && (
        <div
          className="rounded border p-3 text-sm"
          data-testid="autodev-scope-update-pending"
        >
          <p>Check the original scope update before making another change.</p>
          <Button
            variant="outline"
            size="sm"
            disabled={reviewBusy || !reviewCtx}
            onClick={() => {
              if (reviewCtx) {
                void sendScopeUpdate(pendingScopeUpdate, reviewCtx, true);
              }
            }}
          >
            {reviewBusy ? "Checking…" : "Check original scope update"}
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
            {c.kind === "skill" && (
              <>
                <ReviewedScopeLine candidate={c} />
                {scopeControls(c)}
              </>
            )}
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
                <ReviewedScopeLine candidate={c} />
                {scopeControls(c)}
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
                        disabled={
                          applyingId !== null ||
                          !!pendingReview ||
                          !!pendingScopeUpdate ||
                          reviewBusy
                        }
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

      {/* Applied prompt lessons — draft corrections remain unapproved */}
      {promotedUnavailable && promotedSkills.length === 0 && (
        <p
          className="text-sm text-muted-foreground"
          data-testid="autodev-promoted-unavailable"
        >
          Applied prompt lessons are unavailable right now. The rest of the
          review panel is still shown.
        </p>
      )}
      {promotedSkills.length > 0 && (
        <div
          className="space-y-2"
          data-testid="autodev-promoted-skills"
          aria-label="Applied prompt lessons with draft replacements"
        >
          <h4 className="text-sm font-semibold">Applied prompt lessons</h4>
          <p className="text-xs text-muted-foreground">
            Draft a correction while the current instructions stay active.
            Drafting is not approval or application — a separate approve and
            apply is required, and nothing happens automatically.
          </p>
          {promotedSkills.map((c) => {
            const busy =
              replacingId !== null ||
              reviewBusy ||
              !!pendingReview ||
              !!pendingScopeUpdate;
            const enabled = !!reviewCtx && !!c.review_version;
            return (
              <div
                key={c.id}
                className="rounded-md border border-blue-300 bg-blue-50 p-3 space-y-2 dark:border-blue-800 dark:bg-blue-950"
                data-testid={`autodev-promoted-skill-${c.id}`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <Badge variant="secondary">Applied skill</Badge>
                    <span className="min-w-0 break-words font-medium">
                      {c.name}
                    </span>
                    <AgentName agentId={c.agent_id} agentNames={agentNames} />
                  </div>
                </div>
                <div data-testid="autodev-replacement-current">
                  <p className="text-xs text-muted-foreground">
                    Current instructions (still active):
                  </p>
                  <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap rounded bg-muted p-2 text-xs">
                    {c.instructions?.trim()
                      ? c.instructions
                      : "No current instructions recorded."}
                  </pre>
                </div>
                {editingReplacementId === c.id ? (
                  <ReplacementEditor
                    key={`${c.id}:${c.review_version ?? ""}`}
                    candidate={c}
                    busy={busy}
                    enabled={enabled}
                    onSubmit={(instructions) =>
                      void draftReplacement(c, instructions)
                    }
                    onCancel={() => setEditingReplacementId(null)}
                  />
                ) : (
                  <Button
                    variant="outline"
                    size="sm"
                    data-testid={`autodev-replacement-start-${c.id}`}
                    disabled={busy || !enabled}
                    onClick={() => {
                      setError(null);
                      setNotice(null);
                      setEditingReplacementId(c.id);
                    }}
                  >
                    Draft correction
                  </Button>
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
