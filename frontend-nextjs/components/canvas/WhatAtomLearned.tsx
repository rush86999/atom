"use client";

import React, { useEffect, useId, useState } from "react";
import {
  listTrainingProposals,
  type TeachingPoint,
  type TrainingProposal,
} from "@/lib/maturity-api";

const JOURNAL_PREVIEW_COUNT = 4;

const PROPOSAL_STATUS_LABELS: Record<string, string> = {
  pending_approval: "Pending approval",
  approved: "Approved",
  executed: "Executed",
  rejected: "Rejected",
  cancelled: "Cancelled",
  execution_failed: "Execution failed",
};

function proposalStatusLabel(status: string | null | undefined): string {
  if (!status) return "Status not recorded";
  return PROPOSAL_STATUS_LABELS[status] ?? status.replace(/_/g, " ");
}

function isPendingProposal(proposal: TrainingProposal): boolean {
  return proposal.status === "pending_approval";
}

function isApprovedProposal(proposal: TrainingProposal): boolean {
  return proposal.status === "approved" || proposal.status === "executed";
}

function formatTimestamp(value: string | null | undefined): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function safeInternalHref(value: string | null | undefined): string | null {
  if (!value || typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//")) return null;
  // Reject backslashes and control characters rather than normalizing them:
  // browsers can reinterpret `\\` hosts and stripping control bytes can hide
  // a different destination than the one validated here.
  if (/[\\\u0000-\u001f\u007f]/.test(trimmed)) return null;
  return trimmed;
}

function safeText(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function guidanceContextValue(point: TeachingPoint, key: "task" | "category"): string {
  const context = point.context;
  if (!context || typeof context !== "object") return "";
  const value = (context as Record<string, unknown>)[key];
  return typeof value === "string" ? value.trim() : "";
}

function journalSourceLabel(point: TeachingPoint): string {
  if (point.source === "observation") return "Observed correction";
  if (point.source === "teacher") return "Taught lesson";
  return "Recorded guidance";
}

function reviewedFormulaSourceHref(point: TeachingPoint): string | null {
  if (point.reviewed_formula !== true) return null;
  const runId = point.reviewed_formula_source_run_id;
  if (typeof runId !== "string") return null;
  const trimmed = runId.trim();
  if (!trimmed || /[\\\u0000-\u001f\u007f]/.test(trimmed)) return null;
  return safeInternalHref(`/assignments?run=${encodeURIComponent(trimmed)}`);
}

function journalScopeSummary(point: TeachingPoint): string[] {
  const rows: string[] = [];
  const isReviewedFormula = point.reviewed_formula === true;
  if (point.scope === "goal") {
    rows.push(`Scope: goal ${point.goal_id || "(not specified)"}`);
  } else if (!isReviewedFormula) {
    rows.push("Scope: all work");
  }
  if (point.applies_to?.length) {
    rows.push(`Applies to: ${point.applies_to.join(", ")}`);
  }
  const context = point.context && typeof point.context === "object"
    ? point.context
    : null;
  if (context) {
    const entries = Object.entries(context)
      .filter(
        ([key, value]) =>
          key !== "exceptions" &&
          !(isReviewedFormula && (key === "task" || key === "category")) &&
          value !== undefined &&
          value !== null
      )
      .slice(0, 4);
    if (entries.length) {
      rows.push(
        `Context: ${entries
          .map(([key, value]) => `${key}=${String(value)}`)
          .join(", ")}`
      );
    }
  }
  return rows;
}

function ProposalDetails({ proposal }: { proposal: TrainingProposal }) {
  const created = formatTimestamp(proposal.created_at);
  const approved = formatTimestamp(proposal.approved_at);
  const canvasHref = safeInternalHref(proposal.canvas_url);
  return (
    <div className="min-w-0 space-y-1">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="break-words text-xs font-medium text-foreground">
          {proposal.title?.trim() || proposal.id}
        </span>
        <span
          className={`shrink-0 rounded border px-1.5 py-0.5 text-xs font-medium ${
            isPendingProposal(proposal)
              ? "border-border bg-muted text-foreground"
              : isApprovedProposal(proposal)
                ? "border-border bg-secondary text-secondary-foreground"
                : "border-destructive/30 bg-destructive/10 text-destructive"
          }`}
          data-testid="learned-proposal-status"
        >
          {proposalStatusLabel(proposal.status)}
        </span>
        {proposal.expired && (
          <span
            className="shrink-0 rounded border border-destructive/30 bg-destructive/10 px-1.5 py-0.5 text-xs font-medium text-destructive"
            data-testid="learned-proposal-expired"
          >
            Expired
          </span>
        )}
      </div>
      {proposal.description?.trim() && (
        <p className="break-words whitespace-pre-line text-xs text-muted-foreground">
          {proposal.description.trim()}
        </p>
      )}
      {!!proposal.capability_gaps?.length && (
        <p className="break-words text-xs text-muted-foreground">
          Gaps: {proposal.capability_gaps.join(", ")}
        </p>
      )}
      {!!proposal.learning_objectives?.length && (
        <p className="break-words text-xs text-muted-foreground">
          Objectives: {proposal.learning_objectives.join("; ")}
        </p>
      )}
      <div className="flex flex-wrap gap-x-2 gap-y-0.5 text-xs text-muted-foreground">
        {proposal.estimated_duration_hours !== null
          && proposal.estimated_duration_hours !== undefined && (
          <span>~{proposal.estimated_duration_hours}h</span>
        )}
        {created && <span>Created {created}</span>}
        {proposal.approved_by && (
          <span data-testid="learned-proposal-approved-by">
            Approved by {proposal.approved_by}
          </span>
        )}
        {approved && (
          <span data-testid="learned-proposal-approved-at">
            Approved {approved}
          </span>
        )}
        {!proposal.approved_by && !approved && isApprovedProposal(proposal) && (
          <span data-testid="learned-proposal-approval-evidence-missing">
            Approval metadata not returned by the server
          </span>
        )}
        {proposal.active_session_id && (
          <span className="break-all">
            Training session {proposal.active_session_id}
          </span>
        )}
      </div>
      {canvasHref && (
        <p>
          <a
            href={canvasHref}
            className="rounded-sm text-xs font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
            data-testid="learned-proposal-canvas-link"
          >
            Open linked training canvas
          </a>
        </p>
      )}
    </div>
  );
}

/**
 * Read-only "What Atom learned" view for the Training tab.
 *
 * It only projects records that already exist and are authoritative:
 * - the agent's training journal (teaching points) with their recorded scope;
 * - training proposal decisions returned by the existing proposals read API
 *   (plus the pending proposal already resolved by the training context);
 * - links to the existing review/approval/assignment/audit surfaces.
 *
 * It intentionally has no approve/reject/promote controls, and never derives
 * "approved" from a journal entry or learned summary. Assignment-bound freight
 * guidance is only shown by its existing assignment receipt, which is not part
 * of this Training read, so the view reports that gap instead of guessing.
 */
export function WhatAtomLearned({
  agent,
  teachingPoints,
  pendingProposal,
  refreshKey = 0,
}: {
  agent: { id: string; name: string | null } | null;
  teachingPoints: TeachingPoint[];
  pendingProposal: TrainingProposal | null;
  refreshKey?: number;
}) {
  const headingId = useId();
  const journalListId = useId();
  const [showAllJournal, setShowAllJournal] = useState(false);
  const [proposals, setProposals] = useState<TrainingProposal[] | null>(null);
  const [proposalsLoading, setProposalsLoading] = useState(false);
  const [proposalsError, setProposalsError] = useState<string | null>(null);

  const agentId = agent?.id ?? null;
  const agentName = agent?.name?.trim() || agentId || "this agent";

  useEffect(() => {
    setShowAllJournal(false);
  }, [agentId]);

  useEffect(() => {
    let cancelled = false;
    setProposals(null);
    setProposalsError(null);
    setProposalsLoading(false);
    if (!agentId || typeof listTrainingProposals !== "function") return () => {
      cancelled = true;
    };
    setProposalsLoading(true);
    listTrainingProposals({ agentId, limit: 50 })
      .then((rows) => {
        if (cancelled) return;
        const list = Array.isArray(rows) ? rows : [];
        setProposals(
          list.filter((row) => !row.agent_id || row.agent_id === agentId)
        );
      })
      .catch((err) => {
        if (cancelled) return;
        setProposals([]);
        setProposalsError(
          err instanceof Error ? err.message : String(err)
        );
      })
      .finally(() => {
        if (!cancelled) setProposalsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [agentId, refreshKey]);

  const mergedProposals: TrainingProposal[] = [];
  const seenProposalIds = new Set<string>();
  for (const row of proposals ?? []) {
    if (!row?.id || seenProposalIds.has(row.id)) continue;
    seenProposalIds.add(row.id);
    mergedProposals.push(row);
  }
  if (pendingProposal?.id && !seenProposalIds.has(pendingProposal.id)) {
    seenProposalIds.add(pendingProposal.id);
    mergedProposals.push({
      ...pendingProposal,
      status: pendingProposal.status ?? "pending_approval",
    });
  }
  const pendingProposals = mergedProposals.filter(isPendingProposal);
  const approvedProposals = mergedProposals.filter(isApprovedProposal);
  const otherProposals = mergedProposals.filter(
    (proposal) => !isPendingProposal(proposal) && !isApprovedProposal(proposal)
  );

  const visibleJournal = showAllJournal
    ? teachingPoints
    : teachingPoints.slice(0, JOURNAL_PREVIEW_COUNT);
  const hasVisibleFormulaSourceLink = visibleJournal.some(
    (point) => reviewedFormulaSourceHref(point) !== null
  );
  const assignmentsHref = agentId
    ? `/assignments?agent=${encodeURIComponent(agentId)}`
    : "/assignments";

  return (
    <section
      aria-labelledby={headingId}
      className="min-w-0 space-y-2 rounded-lg border border-border bg-card p-2.5 text-card-foreground"
      data-testid="what-atom-learned"
    >
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <h3 id={headingId} className="text-xs font-medium">
          What Atom learned
        </h3>
        <span
          className="rounded border border-border bg-muted px-1.5 py-0.5 text-xs text-muted-foreground"
          data-testid="what-atom-learned-readonly"
        >
          Read-only
        </span>
      </div>
      <p className="text-xs text-muted-foreground">
        Existing records for {agentName}. Read-only; links open existing review
        and audit surfaces.
      </p>

      <nav
        aria-label="Existing review and audit surfaces"
        className="flex flex-wrap gap-x-3 gap-y-1 text-xs"
        data-testid="learned-cross-links"
      >
        <a
          href="/learning"
          className="rounded-sm font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
          data-testid="learned-link-learning"
        >
          Learning review
        </a>
        <a
          href="/approvals"
          className="rounded-sm font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
          data-testid="learned-link-approvals"
        >
          Approvals
        </a>
        <a
          href={assignmentsHref}
          className="rounded-sm font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
          data-testid="learned-link-assignments"
        >
          Assignments
        </a>
        <a
          href="/audit-trail"
          className="rounded-sm font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
          data-testid="learned-link-audit"
        >
          Audit trail
        </a>
        <a
          href="#teaching-points"
          className="rounded-sm font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
          data-testid="learned-link-journal"
        >
          Training journal
        </a>
        <a
          href="#playbook-section"
          className="rounded-sm font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
          data-testid="learned-link-playbooks"
        >
          Playbook queue
        </a>
      </nav>

      <div className="min-w-0 space-y-1.5" data-testid="learned-journal">
        <div className="flex flex-wrap items-center justify-between gap-1">
          <h4 className="text-xs font-medium">
            Recorded guidance
          </h4>
          <span className="text-xs text-muted-foreground" data-testid="learned-journal-count">
            {teachingPoints.length} in training journal
          </span>
        </div>
        <p className="text-xs text-muted-foreground">
          Journal entries are recorded guidance, not approval.
        </p>
        {teachingPoints.length === 0 ? (
          <p className="text-xs text-muted-foreground" data-testid="learned-journal-empty">
            No guidance has been recorded in the training journal yet.
          </p>
        ) : (
          <ul id={journalListId} className="space-y-1.5">
            {visibleJournal.map((point) => {
              const scopeRows = journalScopeSummary(point);
              const formulaSourceHref = reviewedFormulaSourceHref(point);
              const learned = formatTimestamp(point.learned_at);
              const edited = formatTimestamp(point.edited_at);
              const revision =
                typeof point.revision === "number" && point.revision > 0
                  ? point.revision
                  : null;
              return (
                <li
                  key={point.id}
                  className="min-w-0 space-y-1 rounded border border-border bg-background p-2"
                  data-testid="learned-journal-point"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded border border-border bg-muted px-1.5 py-0.5 text-xs font-medium text-foreground">
                      {journalSourceLabel(point)}
                    </span>
                    {point.reviewed_formula && (
                      <span
                        className="rounded border border-border bg-secondary px-1.5 py-0.5 text-xs font-medium text-secondary-foreground"
                        data-testid="learned-journal-formula-label"
                      >
                        Historical Mentor-reviewed workbook guidance
                      </span>
                    )}
                    {point.topic && point.topic !== "general" && (
                      <span className="truncate text-xs text-muted-foreground">
                        {point.topic}
                      </span>
                    )}
                    {revision !== null && (
                      <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                        Journal version {revision}
                      </span>
                    )}
                  </div>
                  {safeText(point.text) && (
                    <p className="break-words whitespace-pre-line text-xs text-foreground">
                      {safeText(point.text)}
                    </p>
                  )}
                  <div
                    className="min-w-0 space-y-0.5 text-xs text-muted-foreground"
                    data-testid="learned-journal-point-evidence"
                  >
                    {scopeRows.map((row) => (
                      <p key={row} className="break-words">{row}</p>
                    ))}
                    {learned && <p>Recorded {learned}</p>}
                    {edited && <p>Corrected {edited}</p>}
                    {point.canvas && (
                      <p className="break-words">
                        Canvas &quot;{point.canvas.name}&quot;
                        {point.canvas.label ? ` (${point.canvas.label})` : ""}
                      </p>
                    )}
                    {point.reviewed_formula && (
                      <div
                        className="min-w-0 space-y-0.5 rounded border border-border bg-muted/40 p-1.5"
                        data-testid="learned-journal-formula-guidance"
                      >
                        {guidanceContextValue(point, "task") && (
                          <p className="break-words text-foreground">
                            Task: {guidanceContextValue(point, "task")}
                          </p>
                        )}
                        {guidanceContextValue(point, "category") && (
                          <p className="break-words text-foreground">
                            Category: {guidanceContextValue(point, "category")}
                          </p>
                        )}
                        {revision !== null && (
                          <p>Formula Revision {revision}</p>
                        )}
                        {formulaSourceHref && (
                          <p>
                            <a
                              href={formulaSourceHref}
                              className="rounded-sm text-xs font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
                              data-testid="learned-journal-formula-run-link"
                            >
                              Source assignment
                            </a>
                          </p>
                        )}
                        <p
                          className="break-words text-foreground"
                          data-testid="learned-journal-formula-note"
                        >
                          Approval is not inferred from this entry. Eligibility
                          and approval live on the source assignment.
                        </p>
                      </div>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
        {teachingPoints.length > JOURNAL_PREVIEW_COUNT && (
          <button
            type="button"
            onClick={() => setShowAllJournal((value) => !value)}
            aria-expanded={showAllJournal}
            aria-controls={journalListId}
            className="rounded-sm text-xs font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
            data-testid="learned-journal-toggle"
          >
            {showAllJournal
              ? "Show fewer journal entries"
              : `Show all ${teachingPoints.length} journal entries`}
          </button>
        )}
      </div>

      <div className="min-w-0 space-y-1.5" data-testid="learned-proposals">
        <div className="flex flex-wrap items-center justify-between gap-1">
          <h4 className="text-xs font-medium">Training session proposals</h4>
          {proposalsLoading && (
            <span role="status" className="text-xs text-muted-foreground" data-testid="learned-proposals-loading">
              Loading proposal records…
            </span>
          )}
        </div>
        <p
          className="text-xs text-muted-foreground"
          data-testid="learned-proposals-separate"
        >
          Training session proposals are separate from journal guidance.
        </p>
        {proposalsError && (
          <p
            role="alert"
            className="break-words rounded border border-destructive/30 bg-destructive/10 px-2 py-1 text-xs text-destructive"
            data-testid="learned-proposals-error"
          >
            Proposal records unavailable: {proposalsError}. Showing only the
            pending proposal from the training context.
          </p>
        )}

        <div className="min-w-0 space-y-1" data-testid="learned-pending-proposals">
          <h5 className="text-xs font-medium text-muted-foreground">
            Pending review ({pendingProposals.length})
          </h5>
          {pendingProposals.length === 0 ? (
            <p className="text-xs text-muted-foreground" data-testid="learned-pending-empty">
              No pending training proposal in the authoritative records.
            </p>
          ) : (
            <ul className="space-y-1.5">
              {pendingProposals.map((proposal) => (
                <li
                  key={proposal.id}
                  className="min-w-0 rounded border border-border bg-background p-2"
                  data-testid="learned-proposal"
                  data-proposal-id={proposal.id}
                >
                  <ProposalDetails proposal={proposal} />
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="min-w-0 space-y-1" data-testid="learned-approved-proposals">
          <h5 className="text-xs font-medium text-muted-foreground">
            Approved / executed scope ({approvedProposals.length})
          </h5>
          {approvedProposals.length === 0 ? (
            <p className="text-xs text-muted-foreground" data-testid="learned-approved-empty">
              No approved training proposal is recorded for this agent.
            </p>
          ) : (
            <ul className="space-y-1.5">
              {approvedProposals.map((proposal) => (
                <li
                  key={proposal.id}
                  className="min-w-0 rounded border border-border bg-background p-2"
                  data-testid="learned-approved-proposal"
                  data-proposal-id={proposal.id}
                >
                  <ProposalDetails proposal={proposal} />
                </li>
              ))}
            </ul>
          )}
        </div>

        {otherProposals.length > 0 && (
          <details className="min-w-0 text-xs text-muted-foreground" data-testid="learned-other-proposals">
            <summary className="cursor-pointer select-none rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card">
              Other recorded proposal outcomes ({otherProposals.length})
            </summary>
            <ul className="mt-1 space-y-1.5">
              {otherProposals.map((proposal) => (
                <li
                  key={proposal.id}
                  className="min-w-0 rounded border border-border bg-background p-2"
                  data-testid="learned-other-proposal"
                  data-proposal-id={proposal.id}
                >
                  <ProposalDetails proposal={proposal} />
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>

      {!hasVisibleFormulaSourceLink && (
        <div
          className="min-w-0 space-y-1 rounded border border-border bg-background p-2"
          data-testid="learned-freight-guidance"
        >
          <h4 className="text-xs font-medium">
            Assignment-bound freight guidance
          </h4>
          <p className="text-xs text-muted-foreground" data-testid="learned-freight-unavailable">
            Journal guidance is not treated as approved freight guidance.
            Eligibility and approval live on the assignment.
          </p>
          <p>
            <a
              href={assignmentsHref}
              className="rounded-sm text-xs font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
              data-testid="learned-freight-assignments-link"
            >
              Review assignment freight evidence
            </a>
          </p>
        </div>
      )}
    </section>
  );
}

export default WhatAtomLearned;
