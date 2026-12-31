import * as React from "react";

export type ResearchEvidenceStatus =
  | "sources_found"
  | "no_results"
  | "unavailable";

export interface ResearchSource {
  url: string;
  title: string;
  publisher_host: string;
  excerpt: string;
  published_date?: string;
}

export interface ResearchEvidence {
  status: ResearchEvidenceStatus;
  sources: ResearchSource[];
}

export interface MentorQuestionResearchProps {
  onSearch: (query: string, publisherDomain?: string) => Promise<void>;
  evidence?: ResearchEvidence;
  earlierEvidence?: ResearchEvidence[];
}

type SearchPhase = "idle" | "pending" | "searched" | "error";
type SafeSource = ResearchSource & { safeUrl: string };

const noticeClass = "rounded-lg border px-3 py-2.5 text-sm leading-5";
const MAX_QUERY_LENGTH = 400;

const notices = {
  neutral: `${noticeClass} border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-700 dark:bg-slate-950/40 dark:text-slate-200`,
  error: `${noticeClass} border-rose-300 bg-rose-50 text-rose-900 dark:border-rose-700/70 dark:bg-rose-950/40 dark:text-rose-100`,
  unavailable: `${noticeClass} border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-700/70 dark:bg-amber-950/40 dark:text-amber-100`,
  empty: `${noticeClass} border-dashed border-slate-300 text-slate-700 dark:border-slate-600 dark:text-slate-200`,
};

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function safeHttpUrl(value: unknown): string | null {
  const candidate = text(value);
  if (!candidate) return null;

  try {
    const url = new URL(candidate);
    const isSafe =
      (url.protocol === "http:" || url.protocol === "https:") &&
      url.hostname.length > 0 &&
      !url.username &&
      !url.password;

    return isSafe ? candidate : null;
  } catch {
    return null;
  }
}

function getSafeSources(evidence?: ResearchEvidence): SafeSource[] {
  if (evidence?.status !== "sources_found" || !Array.isArray(evidence.sources)) {
    return [];
  }

  const sources: SafeSource[] = [];
  for (const source of evidence.sources) {
    const safeUrl = source ? safeHttpUrl(source.url) : null;
    if (safeUrl) sources.push({ ...source, safeUrl });
  }
  return sources;
}

function SourceList({
  sources,
  keyPrefix,
}: {
  sources: SafeSource[];
  keyPrefix: string;
}) {
  return (
    <ul className="space-y-3">
      {sources.map((source, index) => {
        const title = text(source.title);
        const host = text(source.publisher_host);
        const excerpt = text(source.excerpt);
        const date = text(source.published_date);
        const linkLabel = title || host || source.safeUrl;

        return (
          <li key={`${keyPrefix}-${source.safeUrl}-${index}`} className="min-w-0">
            <article className="min-w-0">
              <a
                href={source.safeUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-block max-w-full break-words rounded-sm text-sm font-medium leading-5 text-blue-700 underline decoration-blue-700/50 underline-offset-2 hover:decoration-blue-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600 focus-visible:ring-offset-2 focus-visible:ring-offset-white dark:text-sky-400 dark:decoration-sky-400/50 dark:hover:decoration-sky-400 dark:focus-visible:ring-sky-300 dark:focus-visible:ring-offset-slate-900"
              >
                {linkLabel}
              </a>

              {(host || date) && (
                <p className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-xs leading-5 text-slate-600 dark:text-slate-300">
                  {host && <span className="break-all">{host}</span>}
                  {host && date && <span aria-hidden="true">&middot;</span>}
                  {date && <time dateTime={date}>{date}</time>}
                </p>
              )}

              {excerpt && (
                <p className="mt-1 break-words text-sm leading-6 text-slate-700 dark:text-slate-300">
                  {excerpt}
                </p>
              )}
            </article>
          </li>
        );
      })}
    </ul>
  );
}

export function MentorQuestionResearch({
  onSearch,
  evidence,
  earlierEvidence,
}: MentorQuestionResearchProps) {
  const [query, setQuery] = React.useState("");
  const [publisherDomain, setPublisherDomain] = React.useState("");
  const [phase, setPhase] = React.useState<SearchPhase>("idle");
  const requestRef = React.useRef(0);
  const inFlightRef = React.useRef(false);
  const publisherDomainHintId = React.useId();
  const queryHintId = React.useId();

  React.useEffect(() => {
    return () => {
      requestRef.current += 1;
    };
  }, []);

  const isPending = phase === "pending";
  const trimmedQuery = query.trim();
  const trimmedPublisherDomain = publisherDomain.trim();
  const sources = getSafeSources(evidence);
  const earlierSources = (Array.isArray(earlierEvidence) ? earlierEvidence : []).flatMap(
    (entry) => getSafeSources(entry),
  );
  const hasEarlierSources = earlierSources.length > 0;

  const handleSearch = async () => {
    if (inFlightRef.current || !trimmedQuery) return;

    inFlightRef.current = true;
    const request = ++requestRef.current;
    setQuery(trimmedQuery);
    setPublisherDomain(trimmedPublisherDomain);
    setPhase("pending");

    try {
      if (trimmedPublisherDomain) {
        await onSearch(trimmedQuery, trimmedPublisherDomain);
      } else {
        await onSearch(trimmedQuery);
      }
      if (requestRef.current !== request) return;
      setPhase("searched");
    } catch {
      if (requestRef.current !== request) return;
      setPhase("error");
    } finally {
      if (requestRef.current === request) inFlightRef.current = false;
    }
  };

  let evidenceView: React.ReactNode;

  if (evidence && sources.length > 0) {
    evidenceView = <SourceList sources={sources} keyPrefix="current" />;
  } else if (evidence?.status === "unavailable") {
    evidenceView = (
      <p role="status" className={notices.unavailable}>
        Public research is unavailable right now. Try again.
      </p>
    );
  } else if (evidence) {
    evidenceView = (
      <p role="status" className={notices.empty}>
        No public sources found.
      </p>
    );
  } else {
    evidenceView = (
      <p
        role={phase === "searched" ? "status" : undefined}
        className="text-sm leading-5 text-slate-600 dark:text-slate-300"
      >
        {phase === "searched" ? "No results available." : "No search yet."}
      </p>
    );
  }

  const showEvidence =
    Boolean(evidence) ||
    hasEarlierSources ||
    (!isPending && phase !== "error");

  return (
    <details className="w-full min-w-0 max-w-xl rounded-xl border border-slate-200 bg-white text-slate-900 shadow-sm [color-scheme:light] dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100 dark:[color-scheme:dark]">
      <summary className="cursor-pointer rounded-xl px-4 py-3 text-sm font-semibold leading-5 marker:text-slate-500 hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-600 dark:marker:text-slate-400 dark:hover:bg-slate-800/50 dark:focus-visible:ring-sky-400 sm:px-5">
        Research with sources
      </summary>

      <div className="border-t border-slate-200 px-4 pb-4 pt-4 dark:border-slate-700 sm:px-5">
        <div
          role="search"
          aria-label="Research with sources"
          className="space-y-2"
        >
          <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
            <label className="min-w-0 text-sm font-medium leading-5 text-slate-800 dark:text-slate-200 sm:flex-1">
              <span className="mb-1.5 block">Search terms</span>
              <input
                name="research-query"
                type="search"
                value={query}
                onChange={(event) =>
                  setQuery(event.target.value.slice(0, MAX_QUERY_LENGTH))
                }
                maxLength={MAX_QUERY_LENGTH}
                disabled={isPending}
                autoComplete="off"
                aria-describedby={queryHintId}
                className="block h-11 w-full min-w-0 rounded-lg border border-slate-300 bg-white px-3 text-base text-slate-900 outline-none focus:border-blue-600 focus:ring-2 focus:ring-blue-600/25 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-600 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-50 dark:focus:border-sky-400 dark:focus:ring-sky-400/30 dark:disabled:bg-slate-800 dark:disabled:text-slate-300 sm:text-sm"
              />
            </label>

            <button
              type="button"
              onClick={() => void handleSearch()}
              disabled={isPending || !trimmedQuery}
              aria-busy={isPending || undefined}
              className="inline-flex h-11 w-full shrink-0 items-center justify-center rounded-lg bg-blue-700 px-4 text-sm font-semibold text-white hover:bg-blue-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600 focus-visible:ring-offset-2 focus-visible:ring-offset-white disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-600 dark:bg-sky-400 dark:text-slate-950 dark:hover:bg-sky-300 dark:focus-visible:ring-sky-300 dark:focus-visible:ring-offset-slate-900 dark:disabled:bg-slate-700 dark:disabled:text-slate-200 sm:w-auto"
            >
              Search
            </button>
          </div>

          <div className="min-w-0">
            <label className="block min-w-0 text-sm font-medium leading-5 text-slate-800 dark:text-slate-200">
              <span className="mb-1 block">Publisher domain</span>
              <input
                name="research-publisher-domain"
                type="text"
                value={publisherDomain}
                onChange={(event) => setPublisherDomain(event.target.value)}
                disabled={isPending}
                autoComplete="off"
                placeholder="Optional, for example example.org"
                aria-describedby={publisherDomainHintId}
                className="block h-9 w-full min-w-0 rounded-lg border border-slate-300 bg-white px-2.5 text-base text-slate-900 outline-none placeholder:text-slate-500 focus:border-blue-600 focus:ring-2 focus:ring-blue-600/25 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-600 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-50 dark:placeholder:text-slate-400 dark:focus:border-sky-400 dark:focus:ring-sky-400/30 dark:disabled:bg-slate-800 dark:disabled:text-slate-300 sm:max-w-xs sm:text-sm"
              />
            </label>
            <p id={publisherDomainHintId} className="sr-only">
              Optional, for example example.org
            </p>
          </div>

          <p id={queryHintId} className="text-xs leading-5 text-slate-600 dark:text-slate-300">
            Search terms are sent to a public search provider. Use public information only.
          </p>
        </div>

        {(isPending || phase === "error" || showEvidence) && (
          <div className="mt-3 space-y-3" aria-busy={isPending || undefined}>
            {isPending && (
              <p role="status" className={notices.neutral}>
                Searching public sources&hellip;
              </p>
            )}

            {phase === "error" && (
              <p role="alert" className={notices.error}>
                Search failed. Try again.
              </p>
            )}

            {showEvidence && evidenceView}

            {hasEarlierSources && (
              <details className="rounded-lg border border-slate-200 bg-slate-50/60 dark:border-slate-700 dark:bg-slate-950/30">
                <summary className="cursor-pointer rounded-lg px-3 py-2 text-sm font-medium leading-5 text-slate-800 marker:text-slate-500 hover:bg-slate-100/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-600 dark:text-slate-200 dark:marker:text-slate-400 dark:hover:bg-slate-800/60 dark:focus-visible:ring-sky-400">
                  Earlier sources
                </summary>
                <div className="border-t border-slate-200 px-3 py-3 dark:border-slate-700">
                  <SourceList sources={earlierSources} keyPrefix="earlier" />
                </div>
              </details>
            )}
          </div>
        )}
      </div>
    </details>
  );
}

export default MentorQuestionResearch;
