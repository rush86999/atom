"use client";

import React, {
  type FormEvent,
  useCallback,
  useId,
  useRef,
  useState,
} from "react";
import {
  getModelReview,
  submitModelReview,
  type ModelReviewAction,
  type ModelReviewHistoryEntry,
  type ModelReviewResponse,
} from "@/lib/assignment-api";

export interface ModelDecisionReviewProps {
  runId: string;
  attemptId: string;
  generationId: string;
}

const ACTION_LABELS: Record<ModelReviewAction, string> = {
  flag: "Flagged model error",
  withdraw: "Withdrawn flag",
};

const LINK_BUTTON_CLASS =
  "text-sm font-medium text-blue-600 underline underline-offset-2 hover:text-blue-800 disabled:cursor-not-allowed disabled:text-slate-400 disabled:no-underline";

const INVALID_LOAD_MESSAGE =
  "The server returned an invalid model decision review. Reload to try again.";
const UNVERIFIED_RECEIPT_MESSAGE =
  "The server reply did not confirm this review. Reload to see the latest revision.";

function errorStatus(error: unknown): number | undefined {
  if (typeof error !== "object" || error === null) return undefined;
  const candidate = error as {
    status?: unknown;
    response?: { status?: unknown };
  };
  const status = candidate.response?.status ?? candidate.status;
  return typeof status === "number" ? status : undefined;
}

function errorMessage(error: unknown, fallback: string): string {
  if (errorStatus(error) === 409) {
    return "This review is stale or no longer linked to the generation. Reload to see the latest revision.";
  }
  return error instanceof Error && error.message.trim()
    ? error.message
    : fallback;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isRevision(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isReviewAction(value: unknown): value is ModelReviewAction {
  return value === "flag" || value === "withdraw";
}

function parseHistoryEntry(value: unknown): ModelReviewHistoryEntry | null {
  if (!isRecord(value)) return null;
  const { reviewer_id, at, reason, action, revision } = value;
  if (
    typeof reviewer_id !== "string" ||
    typeof at !== "string" ||
    typeof reason !== "string" ||
    !isReviewAction(action) ||
    !isRevision(revision)
  ) {
    return null;
  }
  return { reviewer_id, at, reason, action, revision };
}

function parseReviewResponse(value: unknown): ModelReviewResponse | null {
  if (!isRecord(value)) return null;
  const { revision, history } = value;
  if (!isRevision(revision) || !Array.isArray(history)) return null;
  const entries: ModelReviewHistoryEntry[] = [];
  for (const item of history) {
    const entry = parseHistoryEntry(item);
    if (!entry) return null;
    entries.push(entry);
  }
  return { revision, history: entries };
}

function parseSubmitReceipt(
  value: unknown,
  expectedRevision: number,
  request: { action: ModelReviewAction; reason: string },
): ModelReviewResponse | null {
  const next = parseReviewResponse(value);
  if (!next) return null;
  const latest =
    next.history.length > 0 ? next.history[next.history.length - 1] : null;
  if (
    !latest ||
    next.revision !== expectedRevision + 1 ||
    latest.revision !== expectedRevision + 1 ||
    latest.action !== request.action ||
    latest.reason !== request.reason
  ) {
    return null;
  }
  return next;
}

export default function ModelDecisionReview({
  runId,
  attemptId,
  generationId,
}: ModelDecisionReviewProps) {
  const [open, setOpen] = useState(false);
  const [review, setReview] = useState<ModelReviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const requestRef = useRef(0);
  const writeRef = useRef(false);
  const reasonId = useId();
  const hintId = useId();

  const load = useCallback(async () => {
    if (writeRef.current) return;
    const request = ++requestRef.current;
    setLoading(true);
    setLoadError(null);
    setSubmitError(null);
    setNotice(null);
    setReason("");
    setReview(null);
    try {
      const raw = await getModelReview(runId, attemptId, generationId);
      if (request !== requestRef.current) return;
      const next = parseReviewResponse(raw);
      if (!next) {
        setLoadError(INVALID_LOAD_MESSAGE);
        return;
      }
      setReview(next);
    } catch (error) {
      if (request !== requestRef.current) return;
      setLoadError(
        errorMessage(error, "Could not load the model decision review."),
      );
    } finally {
      if (request === requestRef.current) setLoading(false);
    }
  }, [runId, attemptId, generationId]);

  const toggle = () => {
    if (submitting || writeRef.current) return;
    if (open) {
      setOpen(false);
      return;
    }
    setOpen(true);
    void load();
  };

  const latest =
    review && review.history.length > 0
      ? review.history[review.history.length - 1]
      : null;
  const action: ModelReviewAction =
    latest?.action === "flag" ? "withdraw" : "flag";
  const buttonLabel = action === "flag" ? "Flag model error" : "Withdraw flag";
  const trimmedReason = reason.trim();
  const reasonValid =
    trimmedReason.length >= 1 && trimmedReason.length <= 300;
  const writeBlocked =
    submitting ||
    loading ||
    !review ||
    Boolean(loadError) ||
    Boolean(submitError);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (writeBlocked || !review || !reasonValid || writeRef.current) return;
    writeRef.current = true;
    setSubmitting(true);
    setSubmitError(null);
    setNotice(null);
    const expectedRevision = review.revision;
    const submittedAction = action;
    const submittedReason = trimmedReason;
    try {
      const raw = await submitModelReview(runId, {
        attempt_id: attemptId,
        generation_id: generationId,
        expected_revision: expectedRevision,
        action: submittedAction,
        reason: submittedReason,
      });
      const next = parseSubmitReceipt(raw, expectedRevision, {
        action: submittedAction,
        reason: submittedReason,
      });
      if (!next) {
        setSubmitError(UNVERIFIED_RECEIPT_MESSAGE);
        return;
      }
      setReview(next);
      setReason("");
      setNotice(
        submittedAction === "flag"
          ? "Model error flagged."
          : "Flag withdrawn.",
      );
    } catch (error) {
      setSubmitError(
        errorMessage(error, "Could not save the model decision review."),
      );
    } finally {
      writeRef.current = false;
      setSubmitting(false);
    }
  };

  return (
    <div className="mt-2 text-sm text-slate-800">
      <button
        type="button"
        aria-expanded={open}
        disabled={submitting}
        onClick={toggle}
        className={LINK_BUTTON_CLASS}
      >
        {open ? "Hide review" : "Review decision"}
      </button>
      {open ? (
        <div className="mt-2 max-w-2xl space-y-3 rounded border border-slate-200 bg-white p-3 shadow-sm">
          {loading ? (
            <p role="status" className="text-slate-600">
              Loading review…
            </p>
          ) : loadError ? (
            <div
              role="alert"
              className="space-y-2 rounded border border-red-200 bg-red-50 p-2 text-red-800"
            >
              <p className="break-words">{loadError}</p>
              <button
                type="button"
                onClick={() => void load()}
                className={LINK_BUTTON_CLASS}
              >
                Reload review
              </button>
            </div>
          ) : review ? (
            <>
              <section aria-label="Prior model decisions" className="space-y-2">
                <h3 className="text-sm font-semibold text-slate-900">
                  Prior decisions
                </h3>
                {review.history.length === 0 ? (
                  <p className="text-slate-600">No prior decisions.</p>
                ) : (
                  <ol className="space-y-2">
                    {review.history.map((entry, index) => (
                      <li
                        key={`${entry.revision}-${index}`}
                        className="rounded border border-slate-200 bg-slate-50 p-2"
                      >
                        <p className="text-xs text-slate-600">
                          <strong className="text-slate-900">
                            {ACTION_LABELS[entry.action]}
                          </strong>
                          <span className="break-all">
                            {` · Reviewer: ${entry.reviewer_id}`}
                          </span>
                          <span>
                            {" · "}
                            <time dateTime={entry.at} className="break-all">
                              {entry.at}
                            </time>
                          </span>
                          <span>{` · Revision ${entry.revision}`}</span>
                        </p>
                        <p className="mt-1 whitespace-pre-wrap break-words text-slate-900">
                          {entry.reason}
                        </p>
                      </li>
                    ))}
                  </ol>
                )}
              </section>
              {notice ? (
                <p role="status" className="break-words text-emerald-700">
                  {notice}
                </p>
              ) : null}
              {submitError ? (
                <div
                  role="alert"
                  className="space-y-2 rounded border border-red-200 bg-red-50 p-2 text-red-800"
                >
                  <p className="break-words">{submitError}</p>
                  <button
                    type="button"
                    onClick={() => void load()}
                    className={LINK_BUTTON_CLASS}
                  >
                    Reload review
                  </button>
                </div>
              ) : null}
              <form onSubmit={handleSubmit} className="space-y-2">
                <p className="break-words text-slate-600">
                  Flag only an actual model error. If the instructions changed,
                  update the assignment instead of flagging the model. Do not
                  include private or identifying information in the reason.
                </p>
                <label
                  htmlFor={reasonId}
                  className="block text-sm font-medium text-slate-900"
                >
                  Reason
                </label>
                <textarea
                  id={reasonId}
                  rows={3}
                  value={reason}
                  disabled={submitting}
                  aria-describedby={hintId}
                  onChange={(event) => setReason(event.target.value)}
                  className="block w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-900 shadow-sm focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-500"
                />
                <p id={hintId} className="text-xs text-slate-600">
                  {`${trimmedReason.length}/300 · Required; no private data.`}
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="submit"
                    disabled={writeBlocked || !reasonValid}
                    className="rounded bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:text-slate-500"
                  >
                    {buttonLabel}
                  </button>
                  {submitting ? (
                    <span role="status" className="text-slate-600">
                      Submitting…
                    </span>
                  ) : null}
                </div>
              </form>
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
