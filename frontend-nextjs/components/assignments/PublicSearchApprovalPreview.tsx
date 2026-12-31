import * as React from "react";

export interface PublicSearchApprovalPreviewProps {
  query: string;
  publisherDomain?: string;
}

// Shown inside the pending approval card, above its actions.
export function PublicSearchApprovalPreview({
  query,
  publisherDomain,
}: PublicSearchApprovalPreviewProps) {
  const publisher = publisherDomain?.trim();

  return (
    <section
      aria-label="Public search preview"
      className="min-w-0 rounded-md border border-amber-300/80 bg-white/70 p-3 text-sm leading-5 text-amber-950 dark:border-amber-700/70 dark:bg-amber-950/30 dark:text-amber-50"
    >
      <h3 className="text-sm font-semibold tracking-tight text-amber-950 dark:text-amber-50">
        Public search
      </h3>

      <dl className="mt-2 space-y-1.5">
        <div className="min-w-0">
          <dt className="font-medium text-amber-800 dark:text-amber-200">
            Search terms
          </dt>
          <dd className="whitespace-pre-wrap break-words font-medium [overflow-wrap:anywhere]">
            {query}
          </dd>
        </div>

        {publisher ? (
          <div className="min-w-0">
            <dt className="font-medium text-amber-800 dark:text-amber-200">
              Publisher
            </dt>
            <dd className="break-words [overflow-wrap:anywhere]">
              {publisher}
            </dd>
          </div>
        ) : null}
      </dl>

      <p className="mt-2 text-sm leading-5 text-amber-900 dark:text-amber-100">
        Approving sends these search terms to a public search provider.
      </p>
    </section>
  );
}
