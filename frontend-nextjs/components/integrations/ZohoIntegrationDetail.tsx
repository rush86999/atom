import React, { useEffect, useState } from "react";
import Link from "next/link";
import { cn } from "../../lib/utils";
import { authFetch } from "@/lib/auth-headers";

interface ZohoAppDetailProps {
  appName: string;
  description: string;
  category: string;
  /** Scopes/services this app's connect flow grants (all via one consent). */
  coveredServices: string[];
  /** Optional per-app deep links, used by the suite-level /integrations/zoho hub. */
  apps?: { name: string; href: string }[];
  /** Where the Back control navigates. Default: the suite hub (/integrations/zoho). */
  backHref?: string;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8001";

type TokenInfo = { provider: string; status: string; expires_at?: string | null };
type SyncInfo = { found: boolean; last_synced?: string | null; auto_sync_enabled?: boolean; entity_types?: string[]; sync_frequency_minutes?: number | null };

/**
 * Shared detail page for every Zoho suite app (Books, Inventory, CRM,
 * WorkDrive, Projects, Mail). One Server-based Zoho app consent connects the
 * services configured for that app — the Connect button opens the platform's
 * unified `GET /api/v1/auth/oauth/zoho/initiate` flow (same as the pilot doc).
 */
const ZohoIntegrationDetail: React.FC<ZohoAppDetailProps> = ({
  appName,
  description,
  category,
  coveredServices,
  apps,
  backHref = "/integrations/zoho",
}) => {
  const [tokenInfo, setTokenInfo] = useState<TokenInfo | null>(null);
  const [syncInfo, setSyncInfo] = useState<SyncInfo | null>(null);
  const [checked, setChecked] = useState(false);
  const [pending, setPending] = useState(false);
  const [connectError, setConnectError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const token =
          typeof window !== "undefined" ? localStorage.getItem("auth_token") : null;
        const headers = { Authorization: `Bearer ${token || ""}` };
        const [tokRes, syncRes] = await Promise.all([
          fetch(`${API_BASE}/api/v1/auth/oauth/tokens`, { headers }),
          fetch(`${API_BASE}/api/data-ingestion/sync-status/zoho`, { headers }),
        ]);
        if (tokRes.ok) {
          const data = await tokRes.json();
          const zoho = (data.integrations || []).find(
            (t: TokenInfo) => t.provider === "zoho"
          );
          if (alive) setTokenInfo(zoho || null);
        }
        if (syncRes.ok) {
          const data = await syncRes.json();
          if (alive) setSyncInfo(data);
        }
      } catch {
        // status checks are best-effort; the connect flow works regardless
      } finally {
        if (alive) setChecked(true);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  const connected = tokenInfo?.status === "active";
  // "expired": a grant that once connected but whose refresh the provider
  // now refuses (all live token rows expired past grace). The green badge
  // used to stay on in this state — it read a local "never disconnected"
  // flag — so the page claimed Connected while every API call failed.
  const expired = tokenInfo?.status === "expired";

  // Browser navigation cannot send the Authorization header, and the unified
  // initiate route fails closed without a valid JWT (header, cookie, or
  // ?token=) — a bare <a href> to it 401'd with "Could not validate
  // credentials". Fetch the provider URL with the JWT in the header
  // (format=json), then navigate to the returned URL; the app JWT never
  // appears in a URL.
  const handleConnect = async () => {
    if (pending) return;
    setConnectError(null);
    setPending(true);
    try {
      const resp = await authFetch("/api/v1/auth/oauth/zoho/initiate?format=json&prompt=consent");
      if (!resp.ok) throw new Error("Initiate failed");
      const data = await resp.json();
      if (!data?.url) throw new Error("No auth URL returned");
      window.location.href = data.url;
    } catch {
      setConnectError("Could not start the Zoho connection. Please try again.");
    } finally {
      setPending(false);
    }
  };

  return (
    // No <Layout> here — _app.tsx already wraps every page in the app shell;
    // wrapping again rendered a second nested sidebar (duplicate navbar bug).
    <div className="p-6">
      <Link
        href={backHref}
        className="inline-flex items-center gap-1.5 text-sm text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-200 mb-4 transition-colors"
      >
        <span aria-hidden>←</span>
        Back
      </Link>
      <div className="flex items-center gap-3">
        <h1 className="text-2xl font-bold mb-2">{appName} Integration</h1>
        {checked && connected && (
          <span
            data-testid="zoho-connected-badge"
            className="mb-2 inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-semibold bg-green-100 text-green-700 dark:bg-green-900/40 dark:text-green-300"
          >
            ● Connected
          </span>
        )}
        {checked && expired && (
          <span
            data-testid="zoho-expired-badge"
            title="The connection exists but Zoho is refusing its token refresh — reconnect to restore access."
            className="mb-2 inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-semibold bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300"
          >
            ● Session expired — reconnect
          </span>
        )}
      </div>
      <p className="text-gray-600 dark:text-gray-400 mb-4">{description}</p>

      <div className="mb-4">
        <span className="text-xs uppercase tracking-wide text-gray-500">
          Category
        </span>
        <span className="ml-2 text-sm">{category}</span>
      </div>

      <div className="mb-6">
        <span className="text-xs uppercase tracking-wide text-gray-500">
          Services covered by this integration
        </span>
        <div className="mt-2 flex flex-wrap gap-2">
          {coveredServices.map((s) => (
            <span
              key={s}
              className={cn(
                "px-2 py-1 rounded-md text-xs font-medium",
                "bg-gray-100 dark:bg-gray-800",
                "text-gray-700 dark:text-gray-300",
              )}
            >
              {s}
            </span>
          ))}
        </div>
      </div>

      {apps && apps.length > 0 && (
        <div className="mb-6">
          <span className="text-xs uppercase tracking-wide text-gray-500">
            Apps in this suite
          </span>
          <div className="mt-2 flex flex-wrap gap-2">
            {apps.map((a) => (
              <a
                key={a.href}
                href={a.href}
                className="px-2 py-1 rounded-md text-xs font-medium bg-blue-50 text-blue-700 hover:bg-blue-100 dark:bg-blue-900/30 dark:text-blue-300"
              >
                {a.name} →
              </a>
            ))}
          </div>
        </div>
      )}

      {checked && connected && (
        <div className="mb-6 p-4 rounded-lg border border-gray-200 dark:border-gray-700 text-sm space-y-1">
          <div>
            <span className="text-gray-500">Grant status: </span>
            <span className="font-medium">active</span>
            {tokenInfo?.expires_at && (
              <span className="text-gray-500">
                {" "}
                · token renews automatically (current expires{" "}
                {new Date(tokenInfo.expires_at).toLocaleString()})
              </span>
            )}
          </div>
          {syncInfo?.found && (
            <div>
              <span className="text-gray-500">Last synced: </span>
              <span className="font-medium">
                {syncInfo.last_synced
                  ? new Date(syncInfo.last_synced).toLocaleString()
                  : "never"}
              </span>
              <span className="text-gray-500">
                {" "}
                · auto-sync {syncInfo.auto_sync_enabled ? "on" : "off"} (every{" "}
                {syncInfo.sync_frequency_minutes ?? 60} min)
              </span>
            </div>
          )}
          <div className="text-gray-500 text-xs pt-1">
            Records land in the agent memory (Sales-tagged) and freshness is
            tracked per record (source modified time + last verified).
          </div>
        </div>
      )}

      {connectError && (
        <div
          role="alert"
          data-testid="zoho-connect-error"
          className="mb-4 p-3 rounded-md border border-red-200 bg-red-50 text-sm text-red-800 dark:border-red-900/60 dark:bg-red-900/20 dark:text-red-200"
        >
          {connectError}
        </div>
      )}

      <button
        type="button"
        onClick={handleConnect}
        disabled={pending}
        aria-busy={pending}
        data-testid="zoho-connect-link"
        className={cn(
          "cursor-pointer disabled:cursor-not-allowed disabled:opacity-60",
          connected
            ? "inline-block border border-gray-300 dark:border-gray-600 text-gray-700 dark:text-gray-200 font-medium px-4 py-2 rounded-md"
            : "inline-block bg-blue-600 hover:bg-blue-700 text-white font-medium px-4 py-2 rounded-md",
        )}
      >
        {pending
          ? "Opening consent..."
          : connected || expired
            ? `Reconnect ${appName}`
            : `Connect ${appName}`}
      </button>
      <p className="text-xs text-gray-500 dark:text-gray-400 mt-3">
        One consent flow connects the services configured for this app. You must
        be signed in to the platform to start the flow.
      </p>
    </div>
  );
};

export default ZohoIntegrationDetail;
