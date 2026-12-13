import React, { useEffect, useId, useRef, useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  History as HistoryIcon,
  Loader2,
  RefreshCw,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { businessFactsAPI } from "@/lib/api-admin";
import type { BusinessFactRevision } from "@/types/jit-verification";

interface FactHistoryProps {
  factId: string;
  currentRevision?: string;
}

type HistoryStatus = "idle" | "loading" | "loaded" | "error";

function formatAction(action: string): string {
  const normalized = action.trim().toLowerCase();

  if (normalized === "verified") return "Citation check";
  if (normalized === "baseline") return "Earlier entry";
  if (!normalized) return "Unknown";

  return normalized
    .split(/[\s_-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function getErrorMessage(error: unknown): string {
  if (typeof error === "object" && error !== null) {
    const candidate = error as {
      message?: unknown;
      userMessage?: unknown;
      response?: { data?: { message?: unknown } };
    };
    const responseMessage = candidate.response?.data?.message;

    if (typeof responseMessage === "string" && responseMessage) {
      return responseMessage;
    }
    if (typeof candidate.userMessage === "string" && candidate.userMessage) {
      return candidate.userMessage;
    }
    if (typeof candidate.message === "string" && candidate.message) {
      return candidate.message;
    }
  }

  return "Please try again.";
}

/**
 * Fact History
 *
 * Loads revision history on demand and renders it as a compact, collapsible
 * list. The parent should key this component by fact ID and revision so a
 * refresh or a switch to another fact cannot show cached history.
 */
export const FactHistory: React.FC<FactHistoryProps> = ({
  factId,
  currentRevision,
}) => {
  const [isOpen, setIsOpen] = useState(false);
  const [status, setStatus] = useState<HistoryStatus>("idle");
  const [revisions, setRevisions] = useState<BusinessFactRevision[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const requestIdRef = useRef(0);
  const panelId = useId();

  useEffect(() => {
    if (!isOpen) return;

    let cancelled = false;
    const requestId = ++requestIdRef.current;

    setStatus("loading");
    setError(null);

    businessFactsAPI
      .getFactHistory(factId)
      .then(({ data }) => {
        if (cancelled || requestId !== requestIdRef.current) return;
        setRevisions(Array.isArray(data) ? data : []);
        setStatus("loaded");
      })
      .catch((requestError) => {
        if (cancelled || requestId !== requestIdRef.current) return;
        setError(getErrorMessage(requestError));
        setStatus("error");
      });

    return () => {
      cancelled = true;
      requestIdRef.current += 1;
    };
  }, [factId, currentRevision, isOpen, reloadToken]);

  const hasCitationCheck = revisions.some(
    (revision) => revision.action.trim().toLowerCase() === "verified"
  );

  return (
    <section className="space-y-2" aria-label="Fact revision history">
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="h-8 gap-1.5"
        aria-expanded={isOpen}
        aria-controls={panelId}
        onClick={() => setIsOpen((open) => !open)}
      >
        <HistoryIcon className="h-4 w-4" aria-hidden="true" />
        {isOpen ? "Hide history" : "Show history"}
        <ChevronDown
          className={`h-3.5 w-3.5 transition-transform ${
            isOpen ? "rotate-180" : ""
          }`}
          aria-hidden="true"
        />
      </Button>

      {isOpen && (
        <div
          id={panelId}
          className="rounded-md border bg-muted/10 p-3"
          aria-busy={status === "loading"}
        >
          {status === "loading" && (
            <div
              role="status"
              className="flex items-center gap-2 py-1 text-sm text-muted-foreground"
            >
              <Loader2
                className="h-4 w-4 animate-spin"
                aria-hidden="true"
              />
              Loading revision history…
            </div>
          )}

          {status === "error" && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-destructive/40 bg-destructive/5 p-2.5">
              <div
                role="alert"
                className="flex min-w-0 items-start gap-2 text-sm"
              >
                <AlertTriangle
                  className="mt-0.5 h-4 w-4 flex-shrink-0 text-destructive"
                  aria-hidden="true"
                />
                <p className="break-words">
                  Could not load revision history. {error}
                </p>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 gap-1.5"
                onClick={() => setReloadToken((token) => token + 1)}
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Retry
              </Button>
            </div>
          )}

          {status === "loaded" && revisions.length === 0 && (
            <p className="py-1 text-sm text-muted-foreground">
              No revision history yet.
            </p>
          )}

          {status === "loaded" && revisions.length > 0 && (
            <>
              {hasCitationCheck && (
                <p className="mb-2 text-xs text-muted-foreground">
                  A citation check tests source availability. Review the source to confirm it supports this rule.
                </p>
              )}

              <ol className="space-y-2" aria-label="Revisions, newest first">
                {revisions.map((revision, index) => {
                  const isCurrent = index === 0;

                  return (
                    <li
                      key={`${revision.revision}-${index}`}
                      className={`rounded-md border border-l-4 p-3 ${
                        isCurrent
                          ? "border-border border-l-primary bg-background"
                          : "border-border/70 border-l-muted-foreground/40 bg-muted/25"
                      }`}
                    >
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        <Badge
                          variant={isCurrent ? "default" : "secondary"}
                          className="text-[11px]"
                        >
                          {isCurrent ? "Latest entry" : "Earlier entry"}
                        </Badge>

                        <div className="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
                          <span className="text-xs text-muted-foreground">
                            Action:
                          </span>
                          <span className="text-sm font-medium">
                            {formatAction(revision.action)}
                          </span>
                        </div>

                        <div className="ml-auto flex min-w-0 flex-wrap items-baseline gap-x-1.5">
                          <span className="text-xs text-muted-foreground">
                            Timestamp:
                          </span>
                          <time
                            dateTime={revision.revision || undefined}
                            className="break-all font-mono text-xs text-muted-foreground"
                          >
                            {revision.revision || "Unknown"}
                          </time>
                        </div>
                      </div>

                      <dl className="mt-2 grid gap-x-4 gap-y-1.5 text-xs sm:grid-cols-2">
                        <div className="min-w-0">
                          <dt className="font-medium text-muted-foreground">
                            Actor
                          </dt>
                          <dd className="break-words">
                            {revision.actor || "Unknown"}
                          </dd>
                        </div>

                        <div className="min-w-0">
                          <dt className="font-medium text-muted-foreground">
                            Domain
                          </dt>
                          <dd className="break-words">
                            {revision.domain || "Unknown"}
                          </dd>
                        </div>

                        <div className="min-w-0 sm:col-span-2">
                          <dt className="font-medium text-muted-foreground">
                            Fact
                          </dt>
                          <dd className="whitespace-pre-wrap break-words">
                            {revision.fact || "Unknown"}
                          </dd>
                        </div>

                        <div className="min-w-0 sm:col-span-2">
                          <dt className="font-medium text-muted-foreground">
                            Reason
                          </dt>
                          <dd className="whitespace-pre-wrap break-words">
                            {revision.reason || "No reason provided."}
                          </dd>
                        </div>

                        <div className="min-w-0">
                          <dt className="font-medium text-muted-foreground">
                            Status
                          </dt>
                          <dd>
                            <Badge variant="outline" className="text-[11px]">
                              {revision.verification_status || "Unknown"}
                            </Badge>
                          </dd>
                        </div>

                        <div className="min-w-0 sm:col-span-2">
                          <dt className="font-medium text-muted-foreground">
                            Citations
                          </dt>
                          <dd>
                            {revision.citations.length === 0 ? (
                              <span className="text-muted-foreground">None</span>
                            ) : (
                              <ul className="flex flex-wrap gap-1.5">
                                {revision.citations.map(
                                  (citation, citationIndex) => (
                                    <li
                                      key={`${citation}-${citationIndex}`}
                                      className="max-w-full"
                                    >
                                      <Badge
                                        variant="outline"
                                        className="max-w-full truncate font-mono text-[11px]"
                                        title={citation}
                                      >
                                        {citation}
                                      </Badge>
                                    </li>
                                  )
                                )}
                              </ul>
                            )}
                          </dd>
                        </div>
                      </dl>
                    </li>
                  );
                })}
              </ol>
            </>
          )}
        </div>
      )}
    </section>
  );
};
