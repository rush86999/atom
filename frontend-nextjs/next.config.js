const path = require('path');
const fs = require('fs');
const { syncMonacoAssets } = require('./scripts/sync-monaco-assets');

// The canvas editor must load offline: bundle monaco-editor's static build
// into public/monaco/vs instead of the loader's jsDelivr default. Run it here
// (not an npm lifecycle hook) so `next dev`, `next build`, the acceptance
// harness, Docker and Tauri all serve the same local assets. Unit tests load
// this config too; they must not copy 15 MB or depend on the generated tree.
if (process.env.NODE_ENV !== 'test') {
  syncMonacoAssets({ log: (message) => console.log(`[next.config] ${message}`) });
}

// API base resolution (fail-fast): NEXT_PUBLIC_API_URL from the real env
// wins; .env.local is a dev convenience fallback; a localhost default is
// ONLY applied in `next dev`. Production builds REFUSE to bake loopback
// into the client bundle — serving such a build from any non-local
// hostname breaks every API call (gap #2 in the UI gap analysis).
const isDev = process.env.NODE_ENV === 'development';
let nextPublicApiUrl = process.env.NEXT_PUBLIC_API_URL || "";
if (!nextPublicApiUrl) {
  try {
    const envLocalPath = path.resolve(__dirname, '.env.local');
    if (fs.existsSync(envLocalPath)) {
      const envLocal = fs.readFileSync(envLocalPath, 'utf8');
      const match = envLocal.match(/NEXT_PUBLIC_API_URL=(.+)/);
      if (match && match[1]) {
        nextPublicApiUrl = match[1].trim();
      }
    }
  } catch (e) {
    // Ignore
  }
}
if (!nextPublicApiUrl && isDev) {
  nextPublicApiUrl = "http://localhost:8001";
}
// Explicit opt-in for same-machine deployments (docker compose on one
// host, where the browser genuinely talks to localhost). Never silent.
const allowLoopback = process.env.NEXT_PUBLIC_ALLOW_LOOPBACK === "1";
if (!nextPublicApiUrl || (/localhost|127\.0\.0\.1/.test(nextPublicApiUrl) && !isDev && !allowLoopback)) {
  throw new Error(
    "[next.config.js] NEXT_PUBLIC_API_URL must be set to the public API origin " +
    "for non-dev builds (got: " + (nextPublicApiUrl || 'unset') + "). " +
    "Refusing to bake a loopback URL into a production client bundle."
  );
}

/** @type {import('next').NextConfig} */
const nextConfig = {
  // Isolated dev/build output for acceptance instances. Two Next servers can
  // share this source tree without clobbering each other's .next cache.
  distDir: process.env.NEXT_DIST_DIR || '.next',
  env: {
    PYTHON_API_SERVICE_BASE_URL: nextPublicApiUrl,
    NEXT_PUBLIC_API_BASE_URL: nextPublicApiUrl,
    PYTHON_BACKEND_URL: nextPublicApiUrl,
  },
  // #11 fix: re-enable compression (the zlib issue was from an old Next.js
  // version — 14+ handles this correctly).
  compress: true,
  reactStrictMode: true,
  // Next.js fails a production build on TypeScript errors unless
  // ignoreBuildErrors is true. Keep the default (false) explicit so no future
  // edit can silently restore "Skipping validation of types". The full-app
  // build/TSC is still the root worktree's acceptance gate; this config only
  // makes the build stop skipping the check.
  typescript: {
    ignoreBuildErrors: false,
  },
  // Next.js 16 removed both `next lint` during `next build` and the `eslint`
  // config option. Lint is NOT exercised or qualified by this config/build;
  // run the repository's ESLint CLI separately.
  output: 'standalone',
  // The Next.js 16 dev-tools floating button (rendered as <nextjs-portal> in
  // the bottom-right corner) intercepts pointer events over the chat input's
  // send button in dev, which breaks both real users and E2E tests. Disabled
  // in dev; the production build has no dev indicators anyway.
  devIndicators: false,
  images: {
    unoptimized: true,
  },
  transpilePackages: ["@chakra-ui/react", "@chakra-ui/icons", "@ark-ui/react"],
  outputFileTracingRoot: process.cwd(),

  // #11 fix: source maps and minification were disabled as a workaround for
  // an old SWC bug. Modern Next.js handles both correctly. Re-enable for
  // production performance and security (unminified bundles expose logic).
  productionBrowserSourceMaps: false,

  experimental: {
    // Next's default shared rewrite proxy timeout is 30000ms. The signed
    // synthetic /api/assignments/from-objective request through the fallback
    // rewrite failed with "socket hang up" at 30s even though the backend
    // returned 200 after 37s. The browser already waits 300000ms with retry
    // disabled, so use a finite 310000ms timeout that lets that work finish
    // with margin. This applies to ALL shared rewrites (afterFiles and
    // fallback), not just employee/assignment endpoints.
    proxyTimeout: 310000,
    externalDir: true,
  },

  // Re-enable minification (was disabled via a workaround for an old SWC bug).
  webpack: (config, { isServer }) => {
    return config;
  },

  // Silence Turbopack + webpack config conflict
  turbopack: {},
  async rewrites() {
    // Browser calls use NEXT_PUBLIC_API_URL, but server-side rewrites must be
    // able to reach the backend over the deployment network (for example the
    // Compose service DNS http://atom-backend:8000). BACKEND_URL takes
    // precedence and keeps working when the public browser origin is
    // localhost:8001. Existing non-Compose callers still fall back to the
    // public URL resolution above. The destinations below are written with a
    // "127.0.0.1:8000" PLACEHOLDER that gets replaced with backendUrl at the
    // end of this function — the 8000s here are NOT the real target.
    const backendUrl = (process.env.BACKEND_URL || process.env.NEXT_PUBLIC_API_URL || nextPublicApiUrl || "http://127.0.0.1:8000").replace(/\/$/, "");
    const rawRewrites = [
      {
        source: "/api/sales/:path*",
        destination: "http://127.0.0.1:8000/api/sales/:path*",
      },
      {
        source: "/api/accounting/:path*",
        destination: "http://127.0.0.1:8000/api/accounting/:path*",
      },
      {
        source: "/api/integrations/:path*",
        destination: "http://127.0.0.1:8000/api/integrations/:path*",
      },
      // Data-ingestion + memory endpoints (sync status, ingestion progress,
      // memory records) — previously only reachable via NEXT_PUBLIC_API_URL.
      {
        source: "/api/data-ingestion/:path*",
        destination: "http://127.0.0.1:8000/api/data-ingestion/:path*",
      },
      {
        source: "/api/memory/:path*",
        destination: "http://127.0.0.1:8000/api/memory/:path*",
      },
      // Round 80b: journey pages (dropbox/telegram/gitlab/xero/monday/whatsapp)
      // call these bare prefixes; the backend boot-mounts the real routers at
      // these exact paths (main_api_app.py "FORCED JOURNEY ROUTER REGISTRATION").
      {
        source: "/api/dropbox/:path*",
        destination: "http://127.0.0.1:8000/api/dropbox/:path*",
      },
      {
        source: "/api/gitlab/:path*",
        destination: "http://127.0.0.1:8000/api/gitlab/:path*",
      },
      {
        source: "/api/monday/:path*",
        destination: "http://127.0.0.1:8000/api/monday/:path*",
      },
      {
        source: "/api/telegram/:path*",
        destination: "http://127.0.0.1:8000/api/telegram/:path*",
      },
      {
        source: "/api/whatsapp/:path*",
        destination: "http://127.0.0.1:8000/api/whatsapp/:path*",
      },
      {
        source: "/api/xero/:path*",
        destination: "http://127.0.0.1:8000/api/xero/:path*",
      },
      {
        source: "/api/chat/:path*",
        destination: "http://127.0.0.1:8000/api/chat/:path*",
      },
      {
        source: "/api/zoho-workdrive/:path*",
        destination: "http://127.0.0.1:8000/api/zoho-workdrive/:path*",
      },
      // Round 83: OneDrive/GDrive integration panels call these bare
      // prefixes; the backend boot-mounts the real journey routers at these
      // exact paths (main_api_app.py "Round 83 journey route repair").
      {
        source: "/api/onedrive/:path*",
        destination: "http://127.0.0.1:8000/api/onedrive/:path*",
      },
      {
        source: "/api/gdrive/:path*",
        destination: "http://127.0.0.1:8000/api/gdrive/:path*",
      },
      {
        source: "/api/ingest-gdrive-document",
        destination: "http://127.0.0.1:8000/api/ingest-gdrive-document",
      },
      {
        source: "/api/v1/:path((?!tasks(?:/|$)|projects(?:/|$)).*)",
        destination: "http://127.0.0.1:8000/api/v1/:path*",
      },
      // NOTE: Do NOT add a broad /api/auth/:path* → backend proxy here.
      // NextAuth's own internal routes — /api/auth/session, /api/auth/csrf,
      // /api/auth/providers, /api/auth/signout — are served by the Next.js
      // [...nextauth].ts handler and must NOT be forwarded to the Python backend.
      // Specific backend auth routes are enumerated individually below.
      {
        source: "/api/shopify/:path*",
        destination: "http://127.0.0.1:8000/api/shopify/:path*",
      },
      {
        source: "/api/workflows/:path*",
        destination: "http://127.0.0.1:8000/api/v1/workflow-ui/:path*",
      },
      {
        source: "/api/ai/:path*",
        destination: "http://127.0.0.1:8000/api/ai/:path*",
      },
      {
        source: "/api/system/:path*",
        destination: "http://127.0.0.1:8000/api/v1/system/:path*",
      },
      {
        source: "/api/analytics/:path*",
        destination: "http://127.0.0.1:8000/api/v1/analytics/:path*",
      },
      {
        source: "/api/business-health/:path*",
        destination: "http://127.0.0.1:8000/api/business-health/:path*",
      },
      {
        source: "/api/workflow-templates",
        destination: `${backendUrl}/api/workflow-templates/`,
      },
      {
        source: "/api/workflow-templates/:path*",
        destination: `${backendUrl}/api/workflow-templates/:path*`,
      },
      {
        source: "/api/workflow-agent/:path*",
        destination: "http://127.0.0.1:8000/api/workflow-agent/:path*",
      },
      {
        source: "/api/v1/employee/:path*",
        destination: "http://127.0.0.1:8000/api/v1/employee/:path*",
      },
      {
        source: "/api/atom-agent/:path*",
        destination: "http://127.0.0.1:8000/api/atom-agent/:path*",
      },
      {
        source: "/api/intelligence/:path*",
        destination: "http://127.0.0.1:8000/api/intelligence/:path*",
      },
      {
        source: "/api/time-travel/:path*",
        destination: "http://127.0.0.1:8000/api/time-travel/:path*",
      },
      // Chat Rewrite
      {
        source: "/api/chat/:path*",
        destination: "http://127.0.0.1:8000/api/chat/:path*",
      },
      // Admin Rewrite
      {
        source: "/api/admin/:path*",
        destination: "http://127.0.0.1:8000/api/admin/:path*",
      },
      {
        source: "/api/admin",
        destination: "http://127.0.0.1:8000/api/admin",
      },
      // Marketing Rewrite
      {
        source: "/api/marketing/:path*",
        destination: "http://127.0.0.1:8000/api/marketing/:path*",
      },
      {
        source: "/api/marketing",
        destination: "http://127.0.0.1:8000/api/marketing",
      },
      // Documents Rewrite
      {
        source: "/api/documents/:path*",
        destination: "http://127.0.0.1:8000/api/documents/:path*",
      },
      {
        source: "/api/documents",
        destination: "http://127.0.0.1:8000/api/documents",
      },
      // Boards Rewrite
      {
        source: "/api/boards/:path*",
        destination: "http://127.0.0.1:8000/api/boards/:path*",
      },
      {
        source: "/api/onboarding/:path*",
        destination: "http://127.0.0.1:8000/api/onboarding/:path*",
      },
      {
        source: "/api/users/:path*",
        destination: "http://127.0.0.1:8000/api/users/:path*",
      },
      // Integration API rewrites (Outlook, etc.)
      {
        source: "/api/integrations/:path*",
        destination: "http://127.0.0.1:8000/api/integrations/:path*",
      },
      // Add general API rewrite for other endpoints
      {
        source: "/api/v1/:path((?!tasks(?:/|$)|projects(?:/|$)).*)",
        destination: "http://127.0.0.1:8000/api/v1/:path*",
      },
      // Specific Auth Rewrites (Delegate only these to Python Backend)
      {
        source: "/api/auth/:service/authorize",
        destination: "http://127.0.0.1:8000/api/auth/:service/authorize",
      },
      {
        source: "/api/auth/:service/initiate",
        destination: "http://127.0.0.1:8000/api/auth/:service/initiate",
      },
      {
        source: "/api/auth/:service/status",
        destination: "http://127.0.0.1:8000/api/auth/:service/status",
      },
      {
        source: "/api/auth/:service/disconnect",
        destination: "http://127.0.0.1:8000/api/auth/:service/disconnect",
      },
      {
        source: "/api/v1/auth/oauth/:path*",
        destination: "http://127.0.0.1:8000/api/v1/auth/oauth/:path*",
      },
      {
        // Exact same-origin web-OIDC family. This must stay in afterFiles so it
        // reaches Python before pages/api/auth/[...nextauth].ts; never broaden
        // it to /api/auth/:path* because NextAuth owns session/csrf/callback.
        source: "/api/auth/sso/oidc/web/:path*",
        destination: "http://127.0.0.1:8000/api/auth/sso/oidc/web/:path*",
      },
      {
        source: "/api/auth/login",
        destination: "http://127.0.0.1:8000/api/auth/login",
      },
      {
        source: "/api/auth/register",
        destination: "http://127.0.0.1:8000/api/auth/register",
      },
      {
        source: "/api/auth/profile",
        destination: "http://127.0.0.1:8000/api/auth/profile",
      },
      {
        source: "/api/auth/me",
        destination: "http://127.0.0.1:8000/api/auth/me",
      },
      {
        source: "/api/auth/accounts",
        destination: "http://127.0.0.1:8000/api/auth/accounts",
      },
      {
        source: "/api/auth/logout",
        destination: "http://127.0.0.1:8000/api/auth/logout",
      },
      {
        source: "/api/auth/refresh",
        destination: "http://127.0.0.1:8000/api/auth/refresh",
      },
      {
        source: "/api/auth/forgot-password",
        destination: "http://127.0.0.1:8000/api/auth/forgot-password",
      },
      {
        source: "/api/auth/reset-password",
        destination: "http://127.0.0.1:8000/api/auth/reset-password",
      },
      {
        source: "/api/auth/verify-token",
        destination: "http://127.0.0.1:8000/api/auth/verify-token",
      },
      {
        source: "/api/auth/change-password",
        destination: "http://127.0.0.1:8000/api/auth/change-password",
      },
      // WA-075: 2FA endpoints are Python-only, but pages/api/auth/[...nextauth].ts
      // is a dynamic catchall that would swallow /api/auth/2fa/* before the
      // fallback rewrite could reach it. Enumerate them exactly in afterFiles
      // (which runs BEFORE dynamic routes); never broaden to /api/auth/:path*.
      {
        source: "/api/auth/2fa/setup",
        destination: "http://127.0.0.1:8000/api/auth/2fa/setup",
      },
      {
        source: "/api/auth/2fa/enable",
        destination: "http://127.0.0.1:8000/api/auth/2fa/enable",
      },
      {
        source: "/api/auth/2fa/disable",
        destination: "http://127.0.0.1:8000/api/auth/2fa/disable",
      },
      {
        source: "/api/atom/:path*",
        destination: "http://127.0.0.1:8000/api/atom/:path*",
      },
      {
        source: "/api/agents",
        destination: "http://127.0.0.1:8000/api/agents/",
      },
      {
        source: "/api/agents/",
        destination: "http://127.0.0.1:8000/api/agents/",
      },
      {
        source: "/api/agents/:path*",
        destination: "http://127.0.0.1:8000/api/agents/:path*",
      },
      // R82: episodic-memory surfaces (MemoryRecallFeed trajectory feed)
      {
        source: "/api/episodes",
        destination: "http://127.0.0.1:8000/api/episodes",
      },
      {
        source: "/api/episodes/:path*",
        destination: "http://127.0.0.1:8000/api/episodes/:path*",
      },
      // R82: agent maturity/training surfaces (Approvals page training proposals)
      {
        source: "/api/maturity",
        destination: "http://127.0.0.1:8000/api/maturity",
      },
      {
        source: "/api/maturity/:path*",
        destination: "http://127.0.0.1:8000/api/maturity/:path*",
      },
      // WebSocket Proxy - REMOVED to prevent ECONNRESET crashes
      // Frontend now connects directly to port 8000 (see hooks/useWebSocket.ts)
      /*
      {
        source: "/ws",
        destination: "http://127.0.0.1:8000/ws",
      },
      {
        source: "/ws/:path*",
        destination: "http://127.0.0.1:8000/ws/:path*",
      }
      */
    ];
    // Tasks/Projects have authenticated Next adapters, including dynamic IDs.
    // afterFiles rewrites run before dynamic routes: exclude these families
    // above so every method reaches the same non-retrying adapter.
    const mapped = rawRewrites.map(rewrite => ({
      ...rewrite,
      destination: rewrite.destination.replace("http://127.0.0.1:8000", backendUrl)
    }));
    // Unknown Python API paths (calendar events, document-ingestion
    // settings, satellite key, risk/forensics, status probes …) must reach
    // the backend too. This is a FALLBACK rewrite: filesystem handlers —
    // including NextAuth's /api/auth/session and /api/auth/_log — resolve
    // first, so the catch-all can never shadow them.
    return {
      afterFiles: mapped,
      fallback: [
        {
          source: "/api/:path*",
          destination: `${backendUrl}/api/:path*`,
        },
      ],
    };
  },
};

const withBundleAnalyzer = require('@next/bundle-analyzer')({
  enabled: process.env.ANALYZE === 'true',
});

module.exports = withBundleAnalyzer(nextConfig);
