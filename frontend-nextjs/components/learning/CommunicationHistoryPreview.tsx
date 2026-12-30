import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  listLearningEmployees,
  previewCommunicationHistory,
  type CommunicationHistoryPreviewReference,
  type CommunicationHistoryPreviewResult,
  type LearningEmployee,
} from "@/lib/conversation-learning-api";

export interface CommunicationHistoryPreviewProps {
  viewerId: string;
}

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const MIN_INDEPENDENT_CONVERSATIONS = 3;
const EVIDENCE_DATE_FORMATTER = new Intl.DateTimeFormat("en-US", {
  year: "numeric",
  month: "short",
  day: "numeric",
  timeZone: "UTC",
});

function formatEvidenceDate(sentAt: string): string {
  const parsed = new Date(sentAt);
  if (Number.isNaN(parsed.getTime())) return sentAt;
  return EVIDENCE_DATE_FORMATTER.format(parsed);
}

function readErrorMessage(error: unknown, fallback: string): string {
  const candidate = error as {
    response?: { data?: { detail?: unknown; message?: unknown } };
    message?: unknown;
  } | null;
  const detail = candidate?.response?.data?.detail;
  if (typeof detail === "string" && detail.trim()) return detail.trim();
  const responseMessage = candidate?.response?.data?.message;
  if (typeof responseMessage === "string" && responseMessage.trim()) {
    return responseMessage.trim();
  }
  if (typeof candidate?.message === "string" && candidate.message.trim()) {
    return candidate.message.trim();
  }
  return fallback;
}

/**
 * Opt-in, read-only preview of a greeting pattern found in the viewer's own
 * recent sent messages to one recipient. It is deliberately self-contained and
 * separate from the lesson review, approval and promotion flows.
 */
export function CommunicationHistoryPreview({
  viewerId,
}: CommunicationHistoryPreviewProps) {
  const baseId = useId();
  const panelId = `communication-history-preview-panel-${baseId}`;
  const employeeFieldId = `communication-history-preview-employee-${baseId}`;
  const recipientFieldId = `communication-history-preview-recipient-${baseId}`;
  const evidenceId = `communication-history-preview-evidence-${baseId}`;

  const [open, setOpen] = useState(false);
  const [employees, setEmployees] = useState<LearningEmployee[] | null>(null);
  const [employeesLoading, setEmployeesLoading] = useState(false);
  const [employeesError, setEmployeesError] = useState<string | null>(null);
  const [selectedEmployeeId, setSelectedEmployeeId] = useState("");
  const [recipient, setRecipient] = useState("");
  const [result, setResult] =
    useState<CommunicationHistoryPreviewResult | null>(null);
  const [requestError, setRequestError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [showEvidence, setShowEvidence] = useState(false);

  const mountedRef = useRef(true);
  const requestSeqRef = useRef(0);
  const inFlightRef = useRef(false);
  const employeesSeqRef = useRef(0);
  const viewerIdRef = useRef(viewerId);
  viewerIdRef.current = viewerId;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestSeqRef.current += 1;
      inFlightRef.current = false;
      employeesSeqRef.current += 1;
    };
  }, []);

  // The disclosure is mounted with key={viewerId}; this effect is a second
  // guard so a viewer change can never inherit another viewer's preview.
  /* eslint-disable react-hooks/set-state-in-effect */
  useEffect(() => {
    requestSeqRef.current += 1;
    inFlightRef.current = false;
    employeesSeqRef.current += 1;
    setOpen(false);
    setEmployees(null);
    setEmployeesLoading(false);
    setEmployeesError(null);
    setSelectedEmployeeId("");
    setRecipient("");
    setResult(null);
    setRequestError(null);
    setSubmitting(false);
    setShowEvidence(false);
  }, [viewerId]);
  /* eslint-enable react-hooks/set-state-in-effect */

  const invalidatePreview = useCallback(() => {
    // Bumping the sequence discards any in-flight response; resetting the
    // flags lets the user immediately start a fresh request after a change.
    requestSeqRef.current += 1;
    inFlightRef.current = false;
    setSubmitting(false);
    setResult(null);
    setRequestError(null);
    setShowEvidence(false);
  }, []);

  const loadEmployees = useCallback(() => {
    const seq = employeesSeqRef.current + 1;
    employeesSeqRef.current = seq;
    setEmployeesLoading(true);
    setEmployeesError(null);
    listLearningEmployees()
      .then((rows) => {
        if (!mountedRef.current || employeesSeqRef.current !== seq) return;
        setEmployees(Array.isArray(rows) ? rows : []);
      })
      .catch((error) => {
        if (!mountedRef.current || employeesSeqRef.current !== seq) return;
        setEmployeesError(
          readErrorMessage(error, "Could not load employees. Try again.")
        );
      })
      .finally(() => {
        if (!mountedRef.current || employeesSeqRef.current !== seq) return;
        setEmployeesLoading(false);
      });
  }, []);

  const handleToggle = () => {
    if (open) {
      // Closing discards the result, any pending request and the form scope.
      invalidatePreview();
      setOpen(false);
      setSelectedEmployeeId("");
      setRecipient("");
      return;
    }
    invalidatePreview();
    setOpen(true);
    if (employees === null && !employeesLoading) {
      loadEmployees();
    }
  };

  const handleEmployeeChange = (event: React.ChangeEvent<HTMLSelectElement>) => {
    invalidatePreview();
    setSelectedEmployeeId(event.target.value);
  };

  const handleRecipientChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    invalidatePreview();
    setRecipient(event.target.value);
  };

  const trimmedRecipient = recipient.trim();
  const recipientLooksExact = EMAIL_PATTERN.test(trimmedRecipient);
  const canSubmit =
    Boolean(viewerId) &&
    selectedEmployeeId !== "" &&
    recipientLooksExact &&
    !submitting;

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (inFlightRef.current) return;
    if (!viewerId || selectedEmployeeId === "" || !recipientLooksExact) return;

    const seq = requestSeqRef.current + 1;
    requestSeqRef.current = seq;
    inFlightRef.current = true;
    setSubmitting(true);
    setResult(null);
    setRequestError(null);
    setShowEvidence(false);
    const viewerAtSubmit = viewerId;

    try {
      const data = await previewCommunicationHistory({
        agent_id: selectedEmployeeId,
        recipient: trimmedRecipient,
      });
      if (
        !mountedRef.current ||
        requestSeqRef.current !== seq ||
        viewerIdRef.current !== viewerAtSubmit
      ) {
        return;
      }
      setResult(data && typeof data === "object" ? data : { available: false });
    } catch (error) {
      if (
        !mountedRef.current ||
        requestSeqRef.current !== seq ||
        viewerIdRef.current !== viewerAtSubmit
      ) {
        return;
      }
      setRequestError(
        readErrorMessage(error, "Could not check greeting style. Try again.")
      );
    } finally {
      if (mountedRef.current && requestSeqRef.current === seq) {
        inFlightRef.current = false;
        setSubmitting(false);
      }
    }
  };

  const responseRecipient =
    result && typeof result.recipient === "string" ? result.recipient.trim() : "";
  const recipientMatchesRequest =
    responseRecipient === "" ||
    responseRecipient.toLowerCase() === trimmedRecipient.toLowerCase();
  const scopedRecipient = responseRecipient || trimmedRecipient;
  const rawGreeting = result?.format_spec?.greeting;
  const greeting = typeof rawGreeting === "string" ? rawGreeting.trim() : "";
  const rawCount = result?.independent_count;
  const independentCount =
    typeof rawCount === "number" &&
    Number.isInteger(rawCount) &&
    rawCount >= MIN_INDEPENDENT_CONVERSATIONS
      ? rawCount
      : null;
  const sourceRevision =
    typeof result?.source_revision === "string"
      ? result.source_revision.trim()
      : "";
  const rawReferences = result?.supporting_references;
  let references: CommunicationHistoryPreviewReference[] = [];
  let evidenceIsComplete = false;

  if (
    greeting.length > 0 &&
    independentCount !== null &&
    sourceRevision.length > 0 &&
    Array.isArray(rawReferences)
  ) {
    const seenMessageIds = new Set<string>();
    const distinctThreadIds = new Set<string>();
    const validated: CommunicationHistoryPreviewReference[] = [];
    let allReferencesValid = true;

    for (const item of rawReferences) {
      if (item === null || typeof item !== "object") {
        allReferencesValid = false;
        break;
      }
      const messageId =
        typeof item.message_id === "string" ? item.message_id.trim() : "";
      const revision =
        typeof item.revision === "string" ? item.revision.trim() : "";
      const threadId =
        typeof item.thread_id === "string" ? item.thread_id.trim() : "";
      const sentAt =
        typeof item.sent_at === "string" ? item.sent_at.trim() : "";
      const referenceGreeting =
        typeof item.greeting === "string" ? item.greeting.trim() : "";

      if (
        messageId.length === 0 ||
        revision.length === 0 ||
        threadId.length === 0 ||
        sentAt.length === 0 ||
        referenceGreeting !== greeting ||
        seenMessageIds.has(messageId)
      ) {
        allReferencesValid = false;
        break;
      }

      seenMessageIds.add(messageId);
      distinctThreadIds.add(threadId);
      validated.push({
        message_id: messageId,
        revision,
        thread_id: threadId,
        sent_at: sentAt,
        greeting: referenceGreeting,
      });
    }

    if (
      allReferencesValid &&
      validated.length >= independentCount &&
      distinctThreadIds.size >= independentCount
    ) {
      references = validated;
      evidenceIsComplete = true;
    }
  }

  const hasSuggestion =
    result !== null &&
    result.available === true &&
    greeting.length > 0 &&
    recipientMatchesRequest &&
    independentCount !== null &&
    evidenceIsComplete;
  const unavailableReason =
    result !== null &&
    !hasSuggestion &&
    typeof result.reason === "string"
      ? result.reason.trim()
      : "";

  if (!viewerId) return null;

  return (
    <section
      aria-label="Outlook greeting style preview"
      className="mt-4 rounded-md border border-slate-200 bg-slate-50 p-3 text-sm text-slate-800 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
    >
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={handleToggle}
        className="flex min-h-[44px] w-full items-center justify-between gap-2 rounded px-1 py-1 text-left text-sm font-medium text-slate-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 dark:text-slate-100"
      >
        <span>Check my Outlook greeting style</span>
        <span aria-hidden="true" className="text-xs text-slate-500 dark:text-slate-400">
          {open ? "▾" : "▸"}
        </span>
      </button>

      <div id={panelId} hidden={!open} className="mt-2">
        {open ? (
          <>
            <p className="mb-3 max-w-prose text-xs leading-5 text-slate-600 dark:text-slate-300">
              Read-only check of your recent sent messages to one recipient. No
              email is sent, and no lesson is saved.
            </p>

            {employeesLoading ? (
              <p
                role="status"
                className="text-xs text-slate-600 dark:text-slate-300"
              >
                Loading employees…
              </p>
            ) : employeesError ? (
              <div
                role="alert"
                className="rounded border border-rose-200 bg-rose-50 p-2 text-xs text-rose-700 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-200"
              >
                <p>{employeesError}</p>
                <button
                  type="button"
                  onClick={loadEmployees}
                  className="mt-1 min-h-[40px] rounded px-1 py-1 font-medium underline focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500"
                >
                  Retry
                </button>
              </div>
            ) : (
              <>
                {employees !== null && employees.length === 0 ? (
                  <p className="mb-2 text-xs text-slate-600 dark:text-slate-300">
                    No employees are available for this account.
                  </p>
                ) : null}
                <form onSubmit={handleSubmit} noValidate aria-busy={submitting}>
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
                    <label
                      htmlFor={employeeFieldId}
                      className="block min-w-0 flex-1 text-xs font-medium text-slate-700 dark:text-slate-200"
                    >
                      Employee
                      <select
                        id={employeeFieldId}
                        data-testid="history-preview-employee"
                        value={selectedEmployeeId}
                        onChange={handleEmployeeChange}
                        className="mt-1 min-h-[44px] w-full rounded border border-slate-300 bg-white px-2 py-2 text-base text-slate-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100"
                      >
                        <option value="">Select an employee</option>
                        {(employees || []).map((employee) => (
                          <option key={employee.id} value={employee.id}>
                            {employee.name}
                          </option>
                        ))}
                      </select>
                    </label>

                    <label
                      htmlFor={recipientFieldId}
                      className="block min-w-0 flex-1 text-xs font-medium text-slate-700 dark:text-slate-200"
                    >
                      Recipient email
                      <input
                        id={recipientFieldId}
                        data-testid="history-preview-recipient"
                        type="email"
                        inputMode="email"
                        autoComplete="off"
                        spellCheck={false}
                        value={recipient}
                        onChange={handleRecipientChange}
                        placeholder="name@example.com"
                        className="mt-1 min-h-[44px] w-full rounded border border-slate-300 bg-white px-2 py-2 text-base text-slate-900 placeholder:text-slate-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100 dark:placeholder:text-slate-500"
                      />
                    </label>
                  </div>

                  <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
                    <button
                      type="submit"
                      data-testid="history-preview-submit"
                      disabled={!canSubmit}
                      className="min-h-[44px] shrink-0 rounded bg-slate-900 px-3 py-2 text-sm font-medium text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-slate-100 dark:text-slate-900"
                    >
                      {submitting ? "Checking…" : "Check greeting pattern"}
                    </button>
                    <p className="text-xs text-slate-600 dark:text-slate-400">
                      Select one employee and enter one exact recipient email
                      address.
                    </p>
                  </div>
                </form>
              </>
            )}

            <div aria-live="polite" className="mt-3">
              {requestError ? (
                <p
                  role="alert"
                  className="break-words rounded border border-rose-200 bg-rose-50 p-2 text-xs text-rose-700 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-200"
                >
                  {requestError}
                </p>
              ) : null}

              {result && hasSuggestion ? (
                <div
                  data-testid="history-preview-result"
                  className="rounded border border-emerald-200 bg-emerald-50 p-3 text-emerald-950 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-100"
                >
                  <p className="break-words text-xs font-medium text-emerald-800 dark:text-emerald-200">
                    Suggested greeting
                  </p>
                  <p className="mt-0.5 break-words text-base font-semibold">
                    “{greeting}”
                  </p>
                  {independentCount !== null ? (
                    <p className="mt-1 break-words text-xs text-emerald-900 dark:text-emerald-200">
                      Seen in {independentCount} independent sent message
                      {independentCount === 1 ? "" : "s"}.
                    </p>
                  ) : null}
                  <p className="mt-1 break-words text-xs text-emerald-900 dark:text-emerald-200">
                    For {scopedRecipient} only.
                  </p>

                  {references.length > 0 ? (
                    <div className="mt-2">
                      <button
                        type="button"
                        aria-expanded={showEvidence}
                        aria-controls={evidenceId}
                        onClick={() => setShowEvidence((visible) => !visible)}
                        className="min-h-[40px] rounded px-2 py-1 text-xs font-medium underline focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500"
                      >
                        {showEvidence ? "Hide dated evidence" : "Show dated evidence"}
                      </button>
                      <div id={evidenceId} hidden={!showEvidence} className="mt-1">
                        {showEvidence ? (
                          <>
                            <p className="break-words text-xs text-emerald-900 dark:text-emerald-200">
                              Dated sent messages for {scopedRecipient}:
                            </p>
                            <ul className="mt-1 list-disc space-y-1 pl-5 text-xs text-emerald-900 dark:text-emerald-200">
                              {references.map((reference, index) => (
                                <li
                                  key={`${reference.sent_at}-${index}`}
                                  className="break-words"
                                >
                                  {formatEvidenceDate(reference.sent_at)}
                                </li>
                              ))}
                            </ul>
                          </>
                        ) : null}
                      </div>
                    </div>
                  ) : null}
                </div>
              ) : result ? (
                <div className="rounded border border-slate-200 bg-white p-2 text-xs text-slate-700 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-300">
                  <p>
                    No consistent greeting suggestion is available for this
                    recipient yet.
                  </p>
                  {unavailableReason ? (
                    <p className="mt-1 break-words">{unavailableReason}</p>
                  ) : null}
                </div>
              ) : null}
            </div>
          </>
        ) : null}
      </div>
    </section>
  );
}

export default CommunicationHistoryPreview;
