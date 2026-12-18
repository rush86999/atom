import React, { useState, useEffect, useSyncExternalStore } from "react";
import { SessionProvider, useSession } from "next-auth/react";
import { ChakraProvider, defaultSystem } from '@chakra-ui/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { AppProps } from "next/app";
import { Toaster } from "sonner";

import { ToastProvider } from "../components/ui/use-toast";
import { GlobalChatWidget } from "../components/GlobalChatWidget";
import "../styles/globals.css";

import Layout from "../components/layout/Layout";
import { useRouter } from "next/router";
import { WakeWordProvider } from "../contexts/WakeWordContext";
import { useCliHandler } from "../hooks/useCliHandler";
import { getCurrentUserId } from "@/lib/identity";
import { checkApiVersion } from "@/lib/apiVersion";
import {
  FALLBACK_PROFILE,
  ProductProfileProvider,
  isRouteEnabled,
  routeCapability,
  useProductProfile,
} from "@/lib/product-profile";
import { NotInRelease } from "@/components/ProductSurface/NotInRelease";
import { RoleRequired } from "@/components/ProductSurface/RoleRequired";
import { useUserRole } from "@/lib/user-role";

const subscribeToNothing = () => () => {};
const getClientMounted = () => true;
const getServerMounted = () => false;

// Dev diagnostics tap: capture load-time errors that kill hydration before
// any component effect can run (the direct-URL freeze on /canvas/[id] left
// no trace in the UI). Module scope so it installs BEFORE React hydrates.
// Read back in the console via window.__atomErrors. Dev only.
if (typeof window !== "undefined" && process.env.NODE_ENV !== "production") {
  const w = window as any;
  if (!w.__atomErrors) {
    w.__atomErrors = [];
    window.addEventListener("error", (e) => {
      const ee = e as ErrorEvent;
      w.__atomErrors.push(
        ee.message
          ? `error: ${ee.message} @ ${ee.filename}:${ee.lineno}`
          : `resource error: ${(e.target as HTMLScriptElement)?.src || (e.target as Element)?.tagName || "unknown"}`
      );
    }, true);  // capture: resource/script load failures don't bubble
    window.addEventListener("unhandledrejection", (e) => {
      w.__atomErrors.push(`rejection: ${String((e as PromiseRejectionEvent).reason).slice(0, 300)}`);
    });
    // React 19 reports hydration/uncaught render failures via console.error
    // (onUncaughtError / onRecoverableError), never reaching window.onerror.
    const origError = console.error.bind(console);
    console.error = (...args: unknown[]) => {
      try {
        w.__atomErrors.push(`console.error: ${args.map(a => (a instanceof Error ? a.stack || a.message : String(a))).join(" ").slice(0, 500)}`);
      } catch { /* never break the caller */ }
      origError(...args);
    };
  }

  // Direct-load route rescue: on direct URL loads the client router can
  // stay un-ready FOREVER — isReady never flips true, React never commits,
  // and the page freezes on its SSR shell (observed live on /canvas/[id]
  // AND /dashboard, Next 16.2.2 dev: zero console errors, zero resource
  // failures, no React keys on #__next — hydration simply never runs).
  // A single router.replace with the REAL location re-parses the route and
  // boots the page (verified live on /canvas/[id]: isReady flips, canvas
  // data loads). Healthy loads flip isReady within the grace period, so
  // the watchdog is a no-op for them; fires at most once per document.
  if (!w.__atomRouteRescue) {
    w.__atomRouteRescue = true;
    const rescue = () => {
      const r = (window as any).next?.router;
      if (!r || r.isReady) return;
      r.replace(window.location.pathname + window.location.search + window.location.hash);
    };
    const arm = () => setTimeout(rescue, 5000);
    if (document.readyState === "complete") arm();
    else window.addEventListener("load", arm, { once: true });
  }
}

const SessionSync: React.FC = () => {
  const { data: session } = useSession();

  useEffect(() => { checkApiVersion(); }, []);
  useEffect(() => {
    if (session && (session as any).backendToken) {
      // An explicit sign-out owns the local credential until a fresh login
      // clears this flag (persistBackendToken). The framework's cookie clear
      // can be slow or unavailable, and this effect runs on every session
      // read — without the gate it silently restores the bearer the user
      // just dropped. Same rule as pages/index.tsx and /auth/signin.
      if (localStorage.getItem('atom_explicit_logout') === '1') return;
      const token = (session as any).backendToken;
      localStorage.setItem('auth_token', token);
      document.cookie = `auth_token=${token}; path=/; max-age=86400; SameSite=Lax`;
    }
  }, [session]);

  return null;
};

const TauriHooks: React.FC = () => {
  useCliHandler();
  return null;
};

function AppSurface({ Component, pageProps, isStandalonePage }: {
  Component: AppProps["Component"];
  pageProps: Record<string, unknown>;
  isStandalonePage: boolean;
}) {
  const router = useRouter();
  const { loading, isRouteAllowed, profile } = useProductProfile();
  const { level: roleLevel, loading: roleLoading } = useUserRole();

  if (typeof window !== "undefined") {
    (window as any).__atomSurface = {
      pathname: router.pathname,
      asPath: router.asPath,
      loading,
      allowed: isRouteAllowed(router.pathname),
      profile: profile.profile,
      capability: profile.routes[router.pathname],
      enabled: profile.capabilities[profile.routes[router.pathname]]?.enabled,
    };
  }

  // Deferred direct links get an explicit scope page instead of a rendered
  // shell. While the profile is loading we only withhold pages that the
  // safe (core) fallback does not know about — core pages render normally,
  // and a deferred page never flashes its working surface first.
  const deferredInFallback = !isRouteEnabled(router.pathname, FALLBACK_PROFILE);
  if (!isStandalonePage && loading && deferredInFallback) {
    return (
      <div className="min-h-[50vh] flex items-center justify-center text-sm text-muted-foreground">
        Checking this surface against the release scope…
      </div>
    );
  }
  if (!isStandalonePage && !loading && !isRouteAllowed(router.pathname)) {
    return <NotInRelease pathname={router.asPath || router.pathname} />;
  }

  // Role-gated core surfaces (Approvals today) render a clean denied state
  // for an authenticated role that cannot use them — never an empty queue.
  const capabilityId = routeCapability(router.pathname, profile.routes);
  const minimumRole = profile.capabilities[capabilityId]?.min_role;
  const roleLevels: Record<string, number> = {
    member: 3, team_lead: 4, workspace_admin: 5, admin: 6, owner: 7,
  };
  if (
    !isStandalonePage &&
    !roleLoading &&
    minimumRole &&
    roleLevel > 0 &&
    roleLevel < (roleLevels[minimumRole] || 0)
  ) {
    return (
      <RoleRequired
        capabilityLabel={profile.capabilities[capabilityId]?.label || "This page"}
        minimum={minimumRole}
      />
    );
  }

  return <Component {...pageProps} />;
}

function MyApp({ Component, pageProps: { session, ...pageProps } }: AppProps) {
  const router = useRouter();
  const mounted = useSyncExternalStore(
    subscribeToNothing,
    getClientMounted,
    getServerMounted
  );
  const [queryClient] = useState(() => new QueryClient({
    defaultOptions: {
      queries: {
        refetchOnWindowFocus: false,
        retry: false,
      },
    },
  }));

  // Pages router exposes pathname during SSR and initial client hydration, so
  // standalone/auth routes never mount the workspace Layout before mount.
  const isStandalonePage =
    router.pathname.startsWith("/auth") ||
    router.pathname === "/login" ||
    router.pathname === "/register" ||
    router.pathname === "/forgot-password" ||
    router.pathname === "/reset-password" ||
    router.pathname === "/oauth/success" ||
    router.pathname === "/oauth/error";

  useEffect(() => {
    // Global Theme Application
    const applyTheme = (theme: string) => {
        const root = document.documentElement;
        if (theme === 'dark') {
            root.classList.add('dark');
        } else if (theme === 'light') {
            root.classList.remove('dark');
        } else {
            const prefersDark = window.matchMedia?.('(prefers-color-scheme: dark)')?.matches ?? false;
            if (prefersDark) {
                root.classList.add('dark');
            } else {
                root.classList.remove('dark');
            }
        }
    };

    const token = typeof window !== 'undefined' ? localStorage.getItem('auth_token') : null;
    if (!token) {
        applyTheme('system');
        return;
    }

    let cancelled = false;
    const loadTheme = async () => {
        try {
            const headers = {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${token}`,
            };
            const res = await fetch(`/api/v1/preferences?user_id=${getCurrentUserId()}&workspace_id=default`, { headers });
            if (res.ok) {
                const data = await res.json();
                if (!cancelled && data && data.theme) {
                    applyTheme(data.theme);
                    return;
                }
            }
            if (!cancelled) applyTheme('system');
        } catch (e) {
            if (!cancelled) applyTheme('system');
        }
    };

    loadTheme();
    return () => { cancelled = true; };
  }, [isStandalonePage]);


  return (
    <SessionProvider session={session} refetchInterval={0} refetchOnWindowFocus={false}>
      <SessionSync />
      <ProductProfileProvider>
        <QueryClientProvider client={queryClient}>
          <TauriHooks />
          <ChakraProvider value={defaultSystem}>
            <ToastProvider>
              <WakeWordProvider>
                {/* Sonner toasts (ProjectCommandCenter, PipelineSettingsPanel, ...)
                    call the `toast` helper from "sonner" — without a mounted
                    <Toaster /> every one of those calls silently no-ops. */}
                <Toaster richColors position="top-right" />
                {isStandalonePage ? (
                  <Component {...pageProps} />
                ) : (
                  <Layout>
                    <AppSurface
                      Component={Component}
                      pageProps={pageProps}
                      isStandalonePage={isStandalonePage}
                    />
                  </Layout>
                )}
                {mounted && !isStandalonePage && <GlobalChatWidget />}
              </WakeWordProvider>
            </ToastProvider>
          </ChakraProvider>
        </QueryClientProvider>
      </ProductProfileProvider>
    </SessionProvider>
  );
}

export default MyApp;

