import React, { useEffect, useState } from 'react';
import { useRouter } from 'next/router';
import Link from 'next/link';
import { Mail, Lock, Eye, EyeOff } from 'lucide-react';
import {
    establishWebSession,
    loginWithBackend,
    persistBackendToken,
} from '../lib/backendAuth';
import { registerWithBackend } from '../lib/registration';
import { safeReturnTo } from '../lib/safe-return-to';
import { startWebSso } from '../lib/sso-web';

export default function LoginPage() {
    const router = useRouter();
    const [isLogin, setIsLogin] = useState(true);
    const [showPassword, setShowPassword] = useState(false);
    const [confirmPassword, setConfirmPassword] = useState('');
    const [isTwoFactorRequired, setIsTwoFactorRequired] = useState(false);
    const [totpCode, setTotpCode] = useState('');
    const [loading, setLoading] = useState(false);
    const [ssoLoading, setSsoLoading] = useState(false);
    const [ssoError, setSsoError] = useState('');
    const [error, setError] = useState('');

    const [formData, setFormData] = useState({
        email: '',
        password: '',
        first_name: '',
        last_name: ''
    });

    // OIDC SSO: navigate directly to the same-origin web handoff endpoint.
    // A preliminary GET would create an OAuth state and then be followed by a
    // second navigation, starting OAuth twice (RFC 9700 one-time-flow rule).
    // The backend validates return_to again; this page validates it before
    // placing it in the request.
    const handleSSO = () => {
        setSsoError('');
        setSsoLoading(true);
        const callbackUrl = typeof router.query.callbackUrl === 'string'
            ? router.query.callbackUrl
            : '/dashboard';
        const returnTo = safeReturnTo(callbackUrl, '/dashboard');
        startWebSso(returnTo);
    };

    useEffect(() => {
        if (typeof router.query.sso_error === 'string') {
            setSsoError('SSO sign-in could not be completed. Please try again.');
        }
    }, [router.query.sso_error]);

    const handleSubmit = async (e: React.FormEvent) => {
        e.preventDefault();
        setError('');
        setLoading(true);

        // Resolve the post-auth redirect target. The middleware sets
        // callbackUrl when bouncing a logged-out user from a deep link; honor
        // it so the user returns to the page they wanted instead of always
        // landing on /dashboard. Guard against open-redirect: only allow
        // relative paths (must start with "/").
        const callbackUrl = typeof router.query.callbackUrl === 'string'
            ? router.query.callbackUrl
            : '/dashboard';
        const safeDest = safeReturnTo(callbackUrl, '/dashboard');

        try {
            if (isLogin) {
                const data = await loginWithBackend(
                    formData.email,
                    formData.password,
                    totpCode || undefined,
                );
                // A real challenge is not a session: keep the form and never
                // persist a token until the TOTP code is accepted.
                if (data.two_factor_required) {
                    setIsTwoFactorRequired(true);
                    setError('');
                    return;
                }
                // The backend login already issued this bearer. Validate it
                // through the installed SDK instead of running another login.
                await establishWebSession(data.access_token);
                persistBackendToken(data.access_token, formData.email);
                router.push(safeDest);
            } else {
                // Register — same rules and error mapping as /auth/signup.
                if (formData.password.length < 8) {
                    throw new Error('Password must be at least 8 characters long');
                }
                if (formData.password !== confirmPassword) {
                    throw new Error('Passwords do not match');
                }
                const data = await registerWithBackend({
                    email: formData.email,
                    password: formData.password,
                    first_name: formData.first_name,
                    last_name: formData.last_name,
                });
                try {
                    await establishWebSession(data.access_token);
                } catch {
                    // The account exists but the browser has no verified web
                    // session. Return to sign-in rather than registering again.
                    setIsLogin(true);
                    setConfirmPassword('');
                    setError(
                        'Your account was created, but the web session could not be established. Please sign in.',
                    );
                    return;
                }
                persistBackendToken(data.access_token, formData.email);
                router.push(safeDest);
            }
        } catch (err: any) {
            if (err.message === 'Invalid 2FA code') {
                setTotpCode('');
            }
            setError(err.message || 'An error occurred');
        } finally {
            setLoading(false);
        }
    };

    return (
        <div className="min-h-screen bg-gradient-to-br from-blue-50 via-purple-50 to-pink-50 dark:from-background dark:via-background dark:to-background flex items-center justify-center p-4">
            <div className="max-w-md w-full">
                <div className="bg-card text-card-foreground border border-transparent dark:border-slate-700 rounded-2xl shadow-2xl dark:shadow-black/40 p-8">
                    {/* Header */}
                    <div className="text-center mb-8">
                        <h1 className="text-3xl font-bold bg-gradient-to-r from-blue-600 to-purple-600 bg-clip-text text-transparent dark:bg-none dark:bg-clip-border dark:text-foreground">
                            ATOM Platform
                        </h1>
                        <p className="text-gray-600 dark:text-muted-foreground mt-2">
                            {isLogin ? 'Welcome back!' : 'Create your account'}
                        </p>
                    </div>

                    {/* Error Message */}
                    {error && (
                        <div data-testid="login-error-message" className="mb-4 p-3 bg-red-100 dark:bg-destructive/20 border border-red-400 dark:border-destructive/60 rounded-lg text-red-700 dark:text-red-200 text-sm">
                            {error}
                        </div>
                    )}

                    {/* Form */}
                    <form onSubmit={handleSubmit} className="space-y-4">
                        {!isLogin && (
                            <>
                                <div>
                                    <label htmlFor="first_name" className="block text-sm font-medium text-gray-700 dark:text-foreground mb-1">
                                        First Name
                                    </label>
                                <input
                                    id="first_name"
                                    type="text"
                                    required
                                    data-testid="login-first-name-input"
                                    value={formData.first_name}
                                        onChange={(e) => setFormData({ ...formData, first_name: e.target.value })}
                                        className="w-full px-4 py-2 border border-gray-300 dark:border-slate-500 rounded-lg bg-white dark:bg-background text-gray-900 dark:text-foreground placeholder:text-gray-400 dark:placeholder:text-muted-foreground transition-colors focus:outline-none focus:ring-2 focus:ring-blue-500 dark:hover:border-slate-400 dark:focus:border-primary-400 dark:focus:ring-primary-400"
                                        placeholder="John"
                                    />
                                </div>
                                <div>
                                    <label htmlFor="last_name" className="block text-sm font-medium text-gray-700 dark:text-foreground mb-1">
                                        Last Name
                                    </label>
                                <input
                                    id="last_name"
                                    type="text"
                                    required
                                    data-testid="login-last-name-input"
                                    value={formData.last_name}
                                        onChange={(e) => setFormData({ ...formData, last_name: e.target.value })}
                                        className="w-full px-4 py-2 border border-gray-300 dark:border-slate-500 rounded-lg bg-white dark:bg-background text-gray-900 dark:text-foreground placeholder:text-gray-400 dark:placeholder:text-muted-foreground transition-colors focus:outline-none focus:ring-2 focus:ring-blue-500 dark:hover:border-slate-400 dark:focus:border-primary-400 dark:focus:ring-primary-400"
                                        placeholder="Doe"
                                    />
                                </div>
                            </>
                        )}

                        <div>
                            <label htmlFor="email" className="block text-sm font-medium text-gray-700 dark:text-foreground mb-1">
                                Email
                            </label>
                            <div className="relative">
                                <Mail className="absolute left-3 top-1/2 transform -translate-y-1/2 w-5 h-5 text-gray-400 dark:text-muted-foreground/80" />
                                <input
                                    id="email"
                                    type="email"
                                    required
                                    data-testid="login-email-input"
                                    value={formData.email}
                                    onChange={(e) => setFormData({ ...formData, email: e.target.value })}
                                    className="w-full pl-10 pr-4 py-2 border border-gray-300 dark:border-slate-500 rounded-lg bg-white dark:bg-background text-gray-900 dark:text-foreground placeholder:text-gray-400 dark:placeholder:text-muted-foreground transition-colors focus:outline-none focus:ring-2 focus:ring-blue-500 dark:hover:border-slate-400 dark:focus:border-primary-400 dark:focus:ring-primary-400"
                                    placeholder="you@example.com"
                                />
                            </div>
                        </div>

                        <div>
                            <div className="flex items-center justify-between mb-1">
                                <label htmlFor="password" className="block text-sm font-medium text-gray-700 dark:text-foreground">
                                    Password
                                </label>
                                {isLogin && (
                                    <Link
                                        href="/auth/forgot-password"
                                        className="text-sm text-blue-600 dark:text-primary-400 hover:underline"
                                    >
                                        Forgot password?
                                    </Link>
                                )}
                            </div>
                            <div className="relative">
                                <Lock className="absolute left-3 top-1/2 transform -translate-y-1/2 w-5 h-5 text-gray-400 dark:text-muted-foreground/80" />
                                <input
                                    id="password"
                                    type={showPassword ? 'text' : 'password'}
                                    required
                                    data-testid="login-password-input"
                                    value={formData.password}
                                    onChange={(e) => setFormData({ ...formData, password: e.target.value })}
                                    className="w-full pl-10 pr-12 py-2 border border-gray-300 dark:border-slate-500 rounded-lg bg-white dark:bg-background text-gray-900 dark:text-foreground placeholder:text-gray-400 dark:placeholder:text-muted-foreground transition-colors focus:outline-none focus:ring-2 focus:ring-blue-500 dark:hover:border-slate-400 dark:focus:border-primary-400 dark:focus:ring-primary-400"
                                    placeholder="••••••••"
                                />
                                <button
                                    type="button"
                                    onClick={() => setShowPassword(!showPassword)}
                                    aria-label={showPassword ? "Hide password" : "Show password"}
                                    className="absolute right-3 top-1/2 transform -translate-y-1/2 text-gray-400 hover:text-gray-600 dark:text-muted-foreground/80 dark:hover:text-foreground"
                                >
                                    {showPassword ? <EyeOff className="w-5 h-5" /> : <Eye className="w-5 h-5" />}
                                </button>
                            </div>
                            {!isLogin && (
                                <p className="mt-1 text-xs text-gray-500 dark:text-muted-foreground/80">
                                    {formData.password.length === 0
                                        ? 'Must be at least 8 characters'
                                        : formData.password.length < 8
                                            ? 'Password must be at least 8 characters'
                                            : confirmPassword.length > 0 && confirmPassword !== formData.password
                                                ? 'Passwords do not match'
                                                : '✓ Password looks good'}
                                </p>
                            )}
                        </div>

                        {isLogin && isTwoFactorRequired && (
                            <div>
                                <label htmlFor="totp_code" className="block text-sm font-medium text-gray-700 dark:text-foreground mb-1">
                                    Security Code
                                </label>
                                <input
                                    id="totp_code"
                                    type="text"
                                    required
                                    autoComplete="one-time-code"
                                    data-testid="login-totp-input"
                                    value={totpCode}
                                    onChange={(e) => setTotpCode(e.target.value)}
                                    className="w-full px-4 py-2 border border-gray-300 dark:border-slate-500 rounded-lg bg-white dark:bg-background text-gray-900 dark:text-foreground placeholder:text-gray-400 dark:placeholder:text-muted-foreground transition-colors focus:outline-none focus:ring-2 focus:ring-blue-500 dark:hover:border-slate-400 dark:focus:border-primary-400 dark:focus:ring-primary-400"
                                    placeholder="Enter 6-digit code"
                                />
                                <p className="mt-1 text-xs text-gray-500 dark:text-muted-foreground/80">
                                    Enter the code from your authenticator app.
                                </p>
                            </div>
                        )}

                        {!isLogin && (
                            <div>
                                <label htmlFor="confirm_password" className="block text-sm font-medium text-gray-700 dark:text-foreground mb-1">
                                    Confirm Password
                                </label>
                                <div className="relative">
                                    <Lock className="absolute left-3 top-1/2 transform -translate-y-1/2 w-5 h-5 text-gray-400 dark:text-muted-foreground/80" />
                                    <input
                                        id="confirm_password"
                                        type={showPassword ? 'text' : 'password'}
                                        required
                                        data-testid="login-confirm-password-input"
                                        value={confirmPassword}
                                        onChange={(e) => setConfirmPassword(e.target.value)}
                                        className="w-full pl-10 pr-4 py-2 border border-gray-300 dark:border-slate-500 rounded-lg bg-white dark:bg-background text-gray-900 dark:text-foreground placeholder:text-gray-400 dark:placeholder:text-muted-foreground transition-colors focus:outline-none focus:ring-2 focus:ring-blue-500 dark:hover:border-slate-400 dark:focus:border-primary-400 dark:focus:ring-primary-400"
                                        placeholder="••••••••"
                                    />
                                </div>
                            </div>
                        )}

                        <button
                            type="submit"
                            disabled={loading}
                            data-testid="login-submit-button"
                            className="w-full py-3 bg-gradient-to-r from-blue-500 to-purple-500 hover:from-blue-600 hover:to-purple-600 dark:bg-none dark:bg-primary-500 dark:hover:bg-primary-400 text-white dark:text-slate-950 font-semibold rounded-lg transition-all transform hover:scale-[1.02] disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                            {loading ? 'Processing...' : isLogin ? 'Sign In' : 'Create Account'}
                        </button>
                    </form>

                    {/* SSO (OIDC) — only meaningful for sign-in */}
                    {isLogin && (
                        <div className="mt-4">
                            <div className="relative my-4">
                                <div className="absolute inset-0 flex items-center">
                                    <span className="w-full border-t border-gray-200 dark:border-slate-700" />
                                </div>
                                <div className="relative flex justify-center text-sm">
                                    <span className="bg-white dark:bg-card px-2 text-gray-500 dark:text-muted-foreground">or</span>
                                </div>
                            </div>
                            {ssoError && (
                                <div data-testid="sso-error-message" className="mb-3 p-3 bg-yellow-100 dark:bg-amber-500/10 border border-yellow-400 dark:border-amber-500/40 rounded-lg text-yellow-700 dark:text-amber-200 text-sm">
                                    {ssoError}
                                </div>
                            )}
                            <button
                                type="button"
                                onClick={handleSSO}
                                disabled={ssoLoading}
                                data-testid="login-sso-button"
                                className="w-full py-3 bg-gradient-to-r from-blue-500 to-purple-500 hover:from-blue-600 hover:to-purple-600 dark:border dark:border-slate-500 dark:bg-none dark:bg-transparent dark:text-foreground dark:hover:border-slate-400 dark:hover:bg-slate-800/60 dark:hover:text-foreground text-white font-semibold rounded-lg transition-all transform hover:scale-[1.02] disabled:opacity-50 disabled:cursor-not-allowed"
                            >
                                {ssoLoading ? 'Redirecting...' : 'Sign in with SSO (OIDC)'}
                            </button>
                        </div>
                    )}

                    {/* Toggle Login/Register */}
                    <div className="mt-6 text-center">
                        <button
                            data-testid="login-toggle-mode"
                            onClick={() => {
                                setIsLogin(!isLogin);
                                setIsTwoFactorRequired(false);
                                setTotpCode('');
                                setError('');
                                setConfirmPassword('');
                            }}
                            className="text-sm text-blue-600 dark:text-primary-400 hover:underline"
                        >
                            {isLogin ? "Don't have an account? Sign up" : 'Already have an account? Sign in'}
                        </button>
                    </div>
                </div>
            </div>
        </div>
    );
}


