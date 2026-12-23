"use client";

import React, { useEffect, useId, useState } from "react";
import {
  listTrainingProposals,
  type TeachingPoint,
  type TrainingProposal,
} from "@/lib/maturity-api";

const JOURNAL_PREVIEW_COUNT = 4;

const NAV_LINK_CLASS =
  "flex min-h-11 min-w-0 items-center whitespace-normal break-words rounded-md px-3 py-2 text-sm font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:bg-muted hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background";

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
  const description = proposal.description?.trim() ?? "";
  const gaps = proposal.capability_gaps?.length
    ? proposal.capability_gaps.join(", ")
    : "";
  const objectives = proposal.learning_objectives?.length
    ? proposal.learning_objectives.join("; ")
    : "";
  const duration = proposal.estimated_duration_hours;
  const hasDuration = duration !== null && duration !== undefined;
  const approvalEvidenceMissing =
    !proposal.approved_by && !approved && isApprovedProposal(proposal);
  const hasMoreDetails = Boolean(
    gaps ||
      objectives ||
      hasDuration ||
      created ||
      proposal.approved_by ||
      approved ||
      proposal.active_session_id
  );
  return (
    <div className="min-w-0 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 break-words text-base font-semibold text-foreground">
          {proposal.title?.trim() || proposal.id}
        </span>
        <span
          className={`shrink-0 rounded border px-2 py-1 text-sm font-medium ${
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
            className="shrink-0 rounded border border-destructive/30 bg-destructive/10 px-2 py-1 text-sm font-medium text-destructive"
            data-testid="learned-proposal-expired"
          >
            Expired
          </span>
        )}
      </div>
      {description && (
        <p className="break-words whitespace-pre-line text-sm leading-relaxed text-muted-foreground">
          {description}
        </p>
      )}
      {approvalEvidenceMissing && (
        <p
          className="break-words text-sm text-muted-foreground"
          data-testid="learned-proposal-approval-evidence-missing"
        >
          Approval metadata not returned by the server.
        </p>
      )}
      {hasMoreDetails && (
        <details
          className="min-w-0 rounded-md border border-border bg-muted/20 text-sm text-muted-foreground"
          data-testid="learned-proposal-more"
        >
          <summary className="min-h-11 cursor-pointer select-none rounded-md px-3 py-3 font-medium text-foreground marker:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background">
            Proposal details
          </summary>
          <div className="space-y-1.5 border-t border-border px-3 py-3">
            {gaps && <p className="break-words">Gaps: {gaps}</p>}
            {objectives && <p className="break-words">Objectives: {objectives}</p>}
            <div className="flex flex-wrap gap-x-3 gap-y-1">
              {hasDuration && <span>~{duration}h</span>}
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
              {proposal.active_session_id && (
                <span className="break-all">
                  Training session {proposal.active_session_id}
                </span>
              )}
            </div>
          </div>
        </details>
      )}
      {canvasHref && (
        <p>
          <a
            href={canvasHref}
            className="inline-flex min-h-11 items-center rounded-sm text-sm font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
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
      className="min-w-0 space-y-4 rounded-lg border border-border bg-card p-4 text-base text-card-foreground sm:p-5"
      data-testid="what-atom-learned"
    >
      <header className="space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3
            id={headingId}
            className="text-lg font-semibold tracking-tight text-foreground"
          >
            What Atom learned
          </h3>
          <span
            className="rounded-full border border-border bg-muted px-2.5 py-1 text-sm font-medium text-foreground"
            data-testid="what-atom-learned-readonly"
          >
            Read-only
          </span>
        </div>
        <p className="text-sm leading-relaxed text-muted-foreground">
          Recorded guidance and training proposals for{" "}
          <span className="font-medium text-foreground">{agentName}</span>.
          Journal guidance is not approval, and proposals are tracked
          separately.
        </p>
      </header>

      <details
        className="min-w-0 rounded-md border border-border bg-background"
        data-testid="learned-nav-disclosure"
      >
        <summary className="min-h-11 cursor-pointer select-none rounded-md px-3 py-3 text-sm font-medium text-foreground marker:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card">
          Review and audit links
          <span className="ml-1 font-normal text-muted-foreground">(6)</span>
        </summary>
        <nav
          aria-label="Existing review and audit surfaces"
          className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,10rem),1fr))] gap-1 border-t border-border p-2"
          data-testid="learned-cross-links"
        >
          <a
            href="/learning"
            className={NAV_LINK_CLASS}
            data-testid="learned-link-learning"
          >
            Learning review
          </a>
          <a
            href="/approvals"
            className={NAV_LINK_CLASS}
            data-testid="learned-link-approvals"
          >
            Approvals
          </a>
          <a
            href={assignmentsHref}
            className={NAV_LINK_CLASS}
            data-testid="learned-link-assignments"
          >
            Assignments
          </a>
          <a
            href="/audit-trail"
            className={NAV_LINK_CLASS}
            data-testid="learned-link-audit"
          >
            Audit trail
          </a>
          <a
            href="#teaching-points"
            className={NAV_LINK_CLASS}
            data-testid="learned-link-journal"
          >
            Training journal
          </a>
          <a
            href="#playbook-section"
            className={NAV_LINK_CLASS}
            data-testid="learned-link-playbooks"
          >
            Playbook queue
          </a>
        </nav>
      </details>

      <div className="min-w-0 space-y-3" data-testid="learned-proposals">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
          <h4 className="text-base font-semibold text-foreground">
            Training proposals
          </h4>
          {proposalsLoading && (
            <span
              role="status"
              className="text-sm text-muted-foreground"
              data-testid="learned-proposals-loading"
            >
              Loading proposal records…
            </span>
          )}
        </div>

        {proposalsError && (
          <p
            role="alert"
            className="break-words rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2.5 text-sm font-medium text-destructive"
            data-testid="learned-proposals-error"
          >
            Proposal records unavailable: {proposalsError}. Showing only the
            pending proposal from the training context.
          </p>
        )}

        {pendingProposals.length > 0 && (
          <div className="min-w-0 space-y-2" data-testid="learned-pending-proposals">
            <h5 className="text-base font-semibold text-foreground">
              Pending review ({pendingProposals.length})
            </h5>
            <ul className="space-y-2">
              {pendingProposals.map((proposal) => (
                <li
                  key={proposal.id}
                  className="min-w-0 rounded-md border border-border bg-background p-3 sm:p-4"
                  data-testid="learned-proposal"
                  data-proposal-id={proposal.id}
                >
                  <ProposalDetails proposal={proposal} />
                </li>
              ))}
            </ul>
          </div>
        )}

        {approvedProposals.length > 0 && (
          <div className="min-w-0 space-y-2" data-testid="learned-approved-proposals">
            <h5 className="text-base font-semibold text-foreground">
              Approved / executed scope ({approvedProposals.length})
            </h5>
            <ul className="space-y-2">
              {approvedProposals.map((proposal) => (
                <li
                  key={proposal.id}
                  className="min-w-0 rounded-md border border-border bg-background p-3 sm:p-4"
                  data-testid="learned-approved-proposal"
                  data-proposal-id={proposal.id}
                >
                  <ProposalDetails proposal={proposal} />
                </li>
              ))}
            </ul>
          </div>
        )}

        {otherProposals.length > 0 && (
          <details
            className="min-w-0 rounded-md border border-border bg-background text-sm text-muted-foreground"
            data-testid="learned-other-proposals"
          >
            <summary className="min-h-11 cursor-pointer select-none rounded-md px-3 py-3 font-medium text-foreground marker:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card">
              Other recorded proposal outcomes ({otherProposals.length})
            </summary>
            <ul className="space-y-2 border-t border-border p-2">
              {otherProposals.map((proposal) => (
                <li
                  key={proposal.id}
                  className="min-w-0 rounded-md border border-border bg-card p-3 sm:p-4"
                  data-testid="learned-other-proposal"
                  data-proposal-id={proposal.id}
                >
                  <ProposalDetails proposal={proposal} />
                </li>
              ))}
            </ul>
          </details>
        )}

        {!proposalsLoading && !proposalsError && mergedProposals.length === 0 && (
          <p
            className="text-sm text-muted-foreground"
            data-testid="learned-proposals-empty"
          >
            No pending reviews or approved training proposals recorded for this
            agent.
          </p>
        )}
      </div>

      <div className="min-w-0 space-y-3" data-testid="learned-journal">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
          <h4 className="text-base font-semibold text-foreground">
            Recorded guidance
          </h4>
          <span className="text-sm text-muted-foreground" data-testid="learned-journal-count">
            {teachingPoints.length} in training journal
          </span>
        </div>
        {teachingPoints.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="learned-journal-empty">
            No guidance has been recorded in the training journal yet.
          </p>
        ) : (
          <ul id={journalListId} className="space-y-2">
            {visibleJournal.map((point) => {
              const scopeRows = journalScopeSummary(point);
              const formulaSourceHref = reviewedFormulaSourceHref(point);
              const learned = formatTimestamp(point.learned_at);
              const edited = formatTimestamp(point.edited_at);
              const revision =
                typeof point.revision === "number" && point.revision > 0
                  ? point.revision
                  : null;
              const topic =
                point.topic && point.topic !== "general" ? point.topic : "";
              return (
                <li
                  key={point.id}
                  className="min-w-0 space-y-2.5 rounded-md border border-border bg-background p-3 sm:p-4"
                  data-testid="learned-journal-point"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded border border-border bg-muted px-2 py-1 text-sm font-medium text-foreground">
                      {journalSourceLabel(point)}
                    </span>
                    {point.reviewed_formula && (
                      <span
                        className="rounded border border-border bg-secondary px-2 py-1 text-sm font-medium text-secondary-foreground"
                        data-testid="learned-journal-formula-label"
                      >
                        Historical Mentor-reviewed workbook guidance
                      </span>
                    )}
                  </div>
                  {safeText(point.text) && (
                    <p className="break-words whitespace-pre-line text-base leading-relaxed text-foreground">
                      {safeText(point.text)}
                    </p>
                  )}
                  <div
                    className="min-w-0 space-y-2"
                    data-testid="learned-journal-point-evidence"
                  >
                    {scopeRows.length > 0 && (
                      <div className="min-w-0 space-y-1 text-sm leading-relaxed text-muted-foreground">
                        {scopeRows.map((row) => (
                          <p key={row} className="break-words">{row}</p>
                        ))}
                      </div>
                    )}
                    {point.reviewed_formula && (
                      <div
                        className="min-w-0 space-y-1.5 rounded-md border border-border bg-muted/40 p-3 text-sm"
                        data-testid="learned-journal-formula-guidance"
                      >
                        {guidanceContextValue(point, "task") && (
                          <p className="break-words font-medium text-foreground">
                            Task: {guidanceContextValue(point, "task")}
                          </p>
                        )}
                        {guidanceContextValue(point, "category") && (
                          <p className="break-words font-medium text-foreground">
                            Category: {guidanceContextValue(point, "category")}
                          </p>
                        )}
                        {revision !== null && (
                          <p className="text-muted-foreground">
                            Formula Revision {revision}
                          </p>
                        )}
                        {formulaSourceHref && (
                          <p>
                            <a
                              href={formulaSourceHref}
                              className="inline-flex min-h-11 items-center rounded-sm text-sm font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
                              data-testid="learned-journal-formula-run-link"
                            >
                              Source assignment
                            </a>
                          </p>
                        )}
                        <p
                          className="break-words text-sm text-foreground"
                          data-testid="learned-journal-formula-note"
                        >
                          Approval is not inferred from this entry. Eligibility
                          and approval live on the source assignment.
                        </p>
                      </div>
                    )}
                    {(learned || edited || revision !== null || topic || point.canvas) && (
                      <details
                        className="min-w-0 rounded-md border border-border bg-muted/20 text-sm text-muted-foreground"
                        data-testid="learned-journal-point-more"
                      >
                        <summary className="min-h-11 cursor-pointer select-none rounded-md px-3 py-3 font-medium text-foreground marker:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background">
                          Entry details
                        </summary>
                        <div className="space-y-1.5 border-t border-border px-3 py-3">
                          {learned && <p>Recorded {learned}</p>}
                          {edited && <p>Corrected {edited}</p>}
                          {revision !== null && <p>Journal version {revision}</p>}
                          {topic && <p className="break-words">Topic: {topic}</p>}
                          {point.canvas && (
                            <p className="break-words">
                              Canvas &quot;{point.canvas.name}&quot;
                              {point.canvas.label ? ` (${point.canvas.label})` : ""}
                            </p>
                          )}
                        </div>
                      </details>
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
            className="inline-flex min-h-11 items-center rounded-md border border-border bg-background px-3 py-2 text-sm font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
            data-testid="learned-journal-toggle"
          >
            {showAllJournal
              ? "Show fewer journal entries"
              : `Show all ${teachingPoints.length} journal entries`}
          </button>
        )}
      </div>

      {!hasVisibleFormulaSourceLink && (
        <div
          className="min-w-0 space-y-2 rounded-md border border-border bg-background p-3 sm:p-4"
          data-testid="learned-freight-guidance"
        >
          <h4 className="text-base font-semibold text-foreground">
            Assignment-bound freight guidance
          </h4>
          <p
            className="text-sm leading-relaxed text-muted-foreground"
            data-testid="learned-freight-unavailable"
          >
            Journal guidance is not treated as approved freight guidance.
            Eligibility and approval live on the assignment.
          </p>
          <p>
            <a
              href={assignmentsHref}
              className="inline-flex min-h-11 items-center rounded-sm text-sm font-medium text-foreground underline decoration-muted-foreground underline-offset-2 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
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
