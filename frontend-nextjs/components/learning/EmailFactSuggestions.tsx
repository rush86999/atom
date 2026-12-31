import React from "react";

export interface EmailEvidenceCitation {
  message_id: string;
  revision: string;
  sent_at?: string | null;
  excerpt: string;
}

export interface EmailFactSuggestion {
  classification: "observed_fact" | "standing_rule" | "one_off";
  statement: string;
  scope: string;
  conflict_note?: string;
  citations: (EmailEvidenceCitation & { sent_at: string })[];
}

export interface EmailFactSuggestionsProps {
  ready: boolean;
  pending: boolean;
  error?: string;
  suggestions: EmailFactSuggestion[] | null;
  onSuggest: () => void;
  existingLessonText?: string;
  lessonDraftBlockedReason?: string;
  onUseAsLessonDraft?: (suggestion: EmailFactSuggestion) => void;
}

const MAX_VISIBLE_SUGGESTIONS = 3;

const CLASSIFICATION_LABELS: Record<EmailFactSuggestion["classification"], string> = {
  observed_fact: "Suggested fact",
  standing_rule: "Suggested rule",
  one_off: "Suggested one-off",
};

export const EVIDENCE_DATE_FORMATTER = new Intl.DateTimeFormat("en-US", {
  year: "numeric", month: "short", day: "numeric", hour: "2-digit",
  minute: "2-digit", second: "2-digit", timeZone: "UTC", timeZoneName: "short",
});

export function formatSentAt(sentAt: string): string {
  const parsed = new Date(sentAt);
  return Number.isNaN(parsed.getTime()) ? sentAt : EVIDENCE_DATE_FORMATTER.format(parsed);
}

export function EmailCitationEvidence({
  citations,
  testId,
  className = "mt-2 min-w-0",
  onToggle,
}: {
  citations: EmailEvidenceCitation[];
  testId?: string;
  className?: string;
  onToggle?: (open: boolean) => void;
}) {
  if (!citations.length) return null;
  return (
    <details
      data-testid={testId}
      className={className}
      onToggle={onToggle
        ? (event) => onToggle(event.currentTarget.open)
        : undefined}
    >
      <summary className="min-h-[44px] cursor-pointer break-words rounded px-1 py-2 text-base font-medium text-slate-800 underline decoration-slate-400 underline-offset-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 dark:text-slate-100 dark:decoration-slate-500">
        Source excerpts
      </summary>
      <div className="mt-1 min-w-0 space-y-2">
        {citations.map((citation, citationIndex) => {
          const sentAt = typeof citation.sent_at === "string" && citation.sent_at.trim()
            ? citation.sent_at : "";
          return (
            <figure key={`${citation.message_id}-${citation.revision}-${citationIndex}`} className="min-w-0 rounded border border-slate-200 bg-slate-50 p-2 text-base text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300">
              {sentAt ? (
                <figcaption className="text-sm leading-5 text-slate-600 dark:text-slate-400">
                  <time dateTime={sentAt} className="font-medium text-slate-800 dark:text-slate-200">{formatSentAt(sentAt)}</time>
                </figcaption>
              ) : null}
              <blockquote className="mt-1 whitespace-pre-wrap break-words border-l-2 border-slate-300 pl-2 text-base leading-6 text-slate-700 dark:border-slate-600 dark:text-slate-300">
                {citation.excerpt}
              </blockquote>
            </figure>
          );
        })}
      </div>
    </details>
  );
}

const PANEL_CLASS = "min-w-0 rounded-md border border-slate-200 bg-slate-50 p-3 text-base text-slate-800 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200";
const CARD_CLASS = "min-w-0 rounded border border-slate-200 bg-white p-3 text-base text-slate-800 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200";
const BOX_CLASS = "break-words rounded border border-slate-200 bg-white p-2 text-base leading-6 text-slate-700 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-300";
const ERROR_CLASS = "break-words rounded border border-rose-200 bg-rose-50 p-2 text-base leading-6 text-rose-700 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-200";

export function EmailFactSuggestions({
  ready,
  pending,
  error,
  suggestions,
  onSuggest,
  existingLessonText,
  lessonDraftBlockedReason,
  onUseAsLessonDraft,
}: EmailFactSuggestionsProps) {
  const errorMessage = error?.trim() ?? "";
  const visible = !errorMessage && !pending && suggestions ? suggestions.slice(0, MAX_VISIBLE_SUGGESTIONS) : [];
  const hasFeedback = Boolean(errorMessage || pending || suggestions !== null);

  return (
    <section aria-label="Suggested email facts" className={PANEL_CLASS}>
      <div className="flex min-w-0 flex-col gap-2 sm:flex-row sm:items-center">
        <button type="button" data-testid="email-fact-suggestions-button" onClick={onSuggest}
          disabled={!ready || pending} aria-busy={pending} aria-describedby="email-fact-suggestions-note"
          className="min-h-[44px] shrink-0 rounded bg-slate-900 px-3 py-2 text-base font-medium text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-slate-100 dark:text-slate-900">
          Suggest facts from this email thread
        </button>
        <p id="email-fact-suggestions-note" data-testid="email-fact-suggestions-note"
          className="min-w-0 break-words text-sm leading-5 text-slate-600 dark:text-slate-300">
          Selecting the button sends authorized excerpts from this thread to the configured model for a preview. Nothing is saved.
        </p>
      </div>

      <div aria-live="polite" aria-atomic="false" className={hasFeedback ? "mt-3" : undefined}>
        {errorMessage ? (
          <p role="alert" data-testid="email-fact-suggestions-error" className={ERROR_CLASS}>{errorMessage}</p>
        ) : pending ? (
          <p role="status" aria-atomic="true" data-testid="email-fact-suggestions-pending" className="break-words text-base leading-6 text-slate-700 dark:text-slate-300">
            Suggesting facts from this email thread…
          </p>
        ) : suggestions !== null && visible.length === 0 ? (
          <p role="status" aria-atomic="true" data-testid="email-fact-suggestions-empty" className={BOX_CLASS}>
            No fact suggestions were found in this email thread.
          </p>
        ) : visible.length > 0 ? (
          <ul data-testid="email-fact-suggestions-results" className="min-w-0 space-y-3">
            {visible.map((suggestion, index) => {
              const citations = Array.isArray(suggestion.citations) ? suggestion.citations : [];
              const scope = suggestion.scope?.trim() || "Not specified";
              const conflictNote = suggestion.conflict_note?.trim();
              const label = CLASSIFICATION_LABELS[suggestion.classification] ?? suggestion.classification;
              const isStandingRule = suggestion.classification === "standing_rule";
              const hasConflict = Boolean(conflictNote);
              const hasExistingLesson = Boolean(existingLessonText?.trim());
              const useDraftBlockedReason = hasExistingLesson
                ? "The proposed lesson already has text. Clear it before using this suggestion."
                : lessonDraftBlockedReason?.trim() || "";
              const canUseAsLessonDraft = isStandingRule && !hasConflict
                && Boolean(onUseAsLessonDraft) && !useDraftBlockedReason
                && Boolean(suggestion.statement.trim());
              return (
                <li key={`${suggestion.classification}-${index}`} data-testid={`email-fact-suggestion-${index}`} className={CARD_CLASS}>
                  <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
                    <span data-testid={`email-fact-classification-${index}`} className="shrink-0 text-sm font-medium text-slate-600 dark:text-slate-300">{label}</span>
                    <span className="min-w-0 break-words text-sm leading-5 text-slate-700 dark:text-slate-300">
                      <span className="font-medium text-slate-900 dark:text-slate-100">Proposed scope: </span>{scope}
                    </span>
                  </div>
                  <p data-testid={`email-fact-statement-${index}`} className="mt-2 break-words text-base leading-6 text-slate-900 dark:text-slate-100">
                    {suggestion.statement}
                  </p>
                  {conflictNote ? (
                    <p data-testid={`email-fact-conflict-${index}`} className="mt-2 break-words rounded border border-amber-200 bg-amber-50 p-2 text-base leading-6 text-amber-950 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
                      <span className="font-semibold">Conflict note: </span>{conflictNote}
                    </p>
                  ) : null}
                  {isStandingRule && !hasConflict ? (
                    <div className="mt-2 space-y-1">
                      <button
                        type="button"
                        data-testid={`email-fact-use-draft-${index}`}
                        onClick={() => onUseAsLessonDraft?.(suggestion)}
                        disabled={!canUseAsLessonDraft}
                        className="min-h-[44px] rounded border border-slate-300 bg-white px-3 py-2 text-base font-medium text-slate-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 disabled:cursor-not-allowed disabled:opacity-50 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100"
                      >
                        Use as lesson draft
                      </button>
                      {useDraftBlockedReason ? (
                        <p data-testid={`email-fact-use-draft-blocked-${index}`} className="break-words text-sm leading-5 text-slate-600 dark:text-slate-300">
                          {useDraftBlockedReason}
                        </p>
                      ) : (
                        <p className="break-words text-sm leading-5 text-slate-600 dark:text-slate-300">
                          Fills the proposed lesson and turns on Guidance only. You enter the typed scope.
                        </p>
                      )}
                    </div>
                  ) : null}
                  {citations.length > 0 ? (
                    <EmailCitationEvidence citations={citations} testId={`email-fact-evidence-${index}`} />
                  ) : null}
                </li>
              );
            })}
          </ul>
        ) : null}
      </div>
    </section>
  );
}

export default EmailFactSuggestions;
