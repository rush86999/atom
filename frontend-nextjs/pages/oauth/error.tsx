import { useRouter } from 'next/router';

type ProviderInfo = {
    name: string;
    href: string;
};

type RecoveryCopy = {
    summary: string;
    detail: string;
};

// Only these static provider names and destinations may ever be rendered.
const PROVIDERS = new Map<string, ProviderInfo>([
    ['zoho', { name: 'Zoho', href: '/integrations/zoho' }],
    ['microsoft', { name: 'Microsoft', href: '/integrations/outlook' }],
]);

const DEFAULT_PROVIDER: ProviderInfo = {
    name: '',
    href: '/integrations',
};

// Copy is keyed by known reason codes so raw query values never reach the UI.
const RECOVERY_COPY = new Map<string, RecoveryCopy>([
    [
        'connection_expired',
        {
            summary: 'This connection link has expired or could not be verified.',
            detail:
                'Avoid old tabs. Start a fresh connection and complete it within 10 minutes.',
        },
    ],
    [
        'provider_rejected',
        {
            summary: 'The sign-in request was cancelled or not approved.',
            detail:
                'The sign-in or permission prompt was declined or closed. Return to the connection page and start a fresh connection.',
        },
    ],
    [
        'token_exchange_failed',
        {
            summary: "We couldn't finish connecting your account.",
            detail:
                "The connection didn't finish. Start a fresh connection from the connection page and try again.",
        },
    ],
]);

const GENERIC_COPY: RecoveryCopy = {
    summary: "We couldn't connect your account.",
    detail:
        'Start a fresh connection from the connection page and try again.',
};

function getProviderInfo(value: unknown): ProviderInfo {
    if (typeof value !== 'string') {
        return DEFAULT_PROVIDER;
    }

    return PROVIDERS.get(value) ?? DEFAULT_PROVIDER;
}

function getRecoveryCopy(value: unknown): RecoveryCopy {
    if (typeof value !== 'string') {
        return GENERIC_COPY;
    }

    return RECOVERY_COPY.get(value) ?? GENERIC_COPY;
}

export default function OAuthError() {
    const router = useRouter();
    const provider = getProviderInfo(router.query.provider);
    const copy = getRecoveryCopy(router.query.reason);
    const ctaLabel = provider.name
        ? `Back to ${provider.name}`
        : 'Back to integrations';

    return (
        <main className="flex min-h-screen items-center justify-center bg-slate-50 px-4 py-10 text-slate-900 antialiased transition-colors sm:px-6 sm:py-16 dark:bg-slate-950 dark:text-slate-100">
            <section
                aria-labelledby="oauth-error-title"
                className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8 dark:border-slate-800 dark:bg-slate-900"
            >
                <div
                    role="alert"
                    aria-labelledby="oauth-error-title"
                    aria-describedby="oauth-error-summary"
                >
                    <div
                        aria-hidden="true"
                        className="mb-5 flex h-12 w-12 items-center justify-center rounded-full bg-amber-50 text-amber-700 dark:bg-amber-400/10 dark:text-amber-300"
                    >
                        <svg
                            className="h-6 w-6"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth={1.5}
                            aria-hidden="true"
                            focusable="false"
                        >
                            <path
                                strokeLinecap="round"
                                strokeLinejoin="round"
                                d="M12 6v6h4.5m4.5 0a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z"
                            />
                        </svg>
                    </div>
                    <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-300">
                        Connection issue
                    </p>
                    <h1
                        id="oauth-error-title"
                        className="text-2xl font-semibold tracking-tight text-slate-900 sm:text-3xl dark:text-white"
                    >
                        Connection incomplete
                    </h1>
                    <p
                        id="oauth-error-summary"
                        className="mt-3 text-base font-medium leading-relaxed text-slate-800 sm:text-lg dark:text-slate-100"
                    >
                        {copy.summary}
                    </p>
                    <p className="mt-2 text-sm leading-relaxed text-slate-600 sm:text-base dark:text-slate-300">
                        {copy.detail}
                    </p>
                </div>
                <div className="mt-6 border-t border-slate-200 pt-6 dark:border-slate-800">
                    <a
                        href={provider.href}
                        className="inline-flex min-h-[44px] w-full items-center justify-center gap-2 rounded-lg bg-blue-700 px-5 py-3 text-sm font-semibold text-white transition-colors hover:bg-blue-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600 focus-visible:ring-offset-2 focus-visible:ring-offset-white motion-reduce:transition-none sm:w-auto dark:bg-blue-400 dark:text-slate-950 dark:hover:bg-blue-300 dark:focus-visible:ring-blue-300 dark:focus-visible:ring-offset-slate-900"
                    >
                        {ctaLabel}
                        <svg
                            className="h-4 w-4"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth={2}
                            aria-hidden="true"
                            focusable="false"
                        >
                            <path
                                strokeLinecap="round"
                                strokeLinejoin="round"
                                d="M13.5 4.5 21 12m0 0-7.5 7.5M21 12H3"
                            />
                        </svg>
                    </a>
                </div>
            </section>
        </main>
    );
}
