import React from "react";
import Link from "next/link";
import { Lock } from "lucide-react";

import { useProductProfile, routeCapability } from "@/lib/product-profile";

/**
 * Honest direct-page state for a surface this release does not include.
 *
 * It names the deferred capability and links to the core jobs that ARE
 * available. Deferred code and data stay in the installation; this is a
 * scope statement, not a deleted feature.
 */
export const NotInRelease: React.FC<{ pathname: string }> = ({ pathname }) => {
  const { profile, source, loading } = useProductProfile();
  const capability = routeCapability(pathname, profile.routes);
  const meta = profile.capabilities[capability];
  const profilePending = source === "fallback" && loading;
  const profileUnavailable = source === "fallback" && !loading;
  const showWorkflowEditorGuidance =
    source === "api" && profile.profile === "core" && capability === "automations";

  return (
    <div className="min-h-[70vh] flex items-center justify-center p-6">
      <div className="max-w-xl w-full rounded-xl border border-border bg-card p-6 shadow-sm sm:p-8">
        <div className="flex items-center gap-3">
          <span className="inline-flex h-10 w-10 items-center justify-center rounded-full bg-muted">
            <Lock className="h-5 w-5 text-muted-foreground" />
          </span>
          <div>
            <h1 className="text-lg font-semibold">
              {meta?.label || "This page"} is not part of this release
            </h1>
            <p className="text-sm text-muted-foreground">
              {profileUnavailable
                ? "The release profile could not be loaded."
                : profilePending
                  ? "Checking the release profile."
                  : `This installation is the ${profile.statement.toLowerCase()}.`}
            </p>
          </div>
        </div>

        {profileUnavailable ? (
          <div className="mt-6 space-y-3 text-sm text-foreground/80">
            <p>
              This page stays restricted until the release profile can be loaded.
              Core routes remain available.
            </p>
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="rounded-md border border-border px-3 py-2 text-sm font-medium hover:bg-muted"
            >
              Reload to retry
            </button>
          </div>
        ) : showWorkflowEditorGuidance ? (
          <section
            aria-labelledby="enable-workflow-editor"
            className="mt-5 space-y-3 text-sm text-foreground/80 sm:mt-6"
          >
            <h2 id="enable-workflow-editor" className="font-medium text-foreground">
              Enable the workflow editor
            </h2>
            <p>
              Before switching to Full, review scheduling and ingestion defaults.
            </p>
            <ol className="list-decimal space-y-2 pl-5">
              <li>
                Then set{" "}
                <code className="break-all rounded bg-muted px-1 py-0.5 font-mono text-[0.8rem]">
                  ATOM_PRODUCT_PROFILE=full
                </code>{" "}
                on the backend.
              </li>
              <li>
                For Docker Compose, follow the storage upgrade guide before
                recreating the{" "}
                <code className="break-all rounded bg-muted px-1 py-0.5 font-mono text-[0.8rem]">
                  atom-backend
                </code>{" "}
                service with your usual Compose file.
              </li>
              <li>For a source install restart the backend.</li>
            </ol>
            <p>
              Before connecting actions, try <strong>Topic Routing Starter</strong>{" "}
              with a configured model.
            </p>
          </section>
        ) : (
          <p className="mt-6 text-sm text-foreground/80">
            {meta?.job
              ? `Deferred: ${meta.job}`
              : "This surface is deferred until its promised job is verified."}{" "}
            The code and any existing data remain in the installation; they are
            simply not exposed here.
          </p>
        )}

        <div className="mt-5 grid grid-cols-2 gap-2 text-sm sm:mt-6">
          <Link className="rounded-md border border-border px-3 py-2 hover:bg-muted" href="/chat">
            Chat
          </Link>
          <Link className="rounded-md border border-border px-3 py-2 hover:bg-muted" href="/documents">
            Data
          </Link>
          <Link className="rounded-md border border-border px-3 py-2 hover:bg-muted" href="/canvas">
            Workspace
          </Link>
          <Link className="rounded-md border border-border px-3 py-2 hover:bg-muted" href="/agents">
            Agents
          </Link>
          <Link className="rounded-md border border-border px-3 py-2 hover:bg-muted" href="/goal-runs">
            Activity
          </Link>
          <Link className="rounded-md border border-border px-3 py-2 hover:bg-muted" href="/settings">
            Settings
          </Link>
        </div>

        <p className="mt-5 text-xs text-muted-foreground sm:mt-6">
          Requested path: <code>{pathname}</code>
        </p>
      </div>
    </div>
  );
};

export default NotInRelease;
