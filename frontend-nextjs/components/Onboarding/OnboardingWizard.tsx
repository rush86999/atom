
import React, { useEffect, useRef, useState } from "react";
import { useRouter } from "next/router";
import { FaRobot, FaCheckCircle, FaRocket, FaPlug, FaKey } from "react-icons/fa";
import {
    Dialog,
    DialogContent,
    DialogHeader,
    DialogTitle,
    DialogDescription,
    DialogFooter,
} from "../ui/dialog";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Label } from "../ui/label";
import { useToast } from "../ui/use-toast";
import { cn } from "../../lib/utils";

interface OnboardingWizardProps {
    isOpen: boolean;
    onClose: () => void;
    user: any;
    onUpdate: (data: any) => void;
}

const steps = [
    { title: "Welcome", description: "Start here" },
    { title: "Profile", description: "Set up details" },
    { title: "Connect", description: "AI Configuration" },
    { title: "Ready", description: "Let's go" },
];

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";

// P1.2 — seed providers for the inline API-key card. The dropdown is
// populated live from GET /api/ai/providers (tenant-scoped provider registry,
// api/byok_routes.py) when the user reaches step 2, so it stays in sync with
// what the backend can actually store — it used to be hardcoded and was
// missing OpenRouter and others. This list remains as the offline fallback.
const API_KEY_PROVIDERS = [
    { id: "openai", label: "OpenAI", placeholder: "sk-..." },
    { id: "openrouter", label: "OpenRouter", placeholder: "sk-or-..." },
    { id: "anthropic", label: "Anthropic", placeholder: "sk-ant-..." },
    { id: "deepseek", label: "DeepSeek", placeholder: "sk-..." },
    { id: "glm", label: "GLM (z.ai)", placeholder: "..." },
];

// The bundled local sample works without a model. This points at the
// project README's first-use section; keep the anchor in sync with the README.
const FIRST_USE_GUIDE_URL =
    "https://github.com/rush86999/atom#try-atom-locally";

type ProviderCheckKind =
    | "success"
    | "empty"
    | "unavailable"
    | "auth"
    | "quota"
    | "malformed"
    | "configured_unavailable";

interface SavedProvider {
    id: string;
    label: string;
}

interface ProviderCheckState {
    kind: ProviderCheckKind;
    models: string[];
    modelCount: number | null;
    configuredModel: string | null;
}

const PROVIDER_CHECK_COPY: Record<
    ProviderCheckKind,
    { title: string; description: string; className: string }
> = {
    success: {
        title: "Model catalogue available",
        description:
            "The catalogue lists models the provider offers. This does not measure task quality or confirm the configured model will run; no task or inference was run.",
        className:
            "border-green-200 bg-green-50 text-green-900 dark:border-green-900 dark:bg-green-950/40 dark:text-green-200",
    },
    empty: {
        title: "No models in catalogue",
        description:
            "Pull a model for Ollama or confirm model access, then check again. You can continue without a model and configure it later in Settings → AI.",
        className:
            "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200",
    },
    unavailable: {
        title: "Provider unavailable",
        description:
            "Confirm it is running, check your network, and try again. You can continue without a model and configure it later in Settings → AI.",
        className:
            "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200",
    },
    auth: {
        title: "Provider authentication failed",
        description:
            "Re-enter a valid API key in Settings → AI, then check again. You can continue without a model.",
        className:
            "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200",
    },
    quota: {
        title: "Provider quota or rate limit reached",
        description:
            "Review the provider plan or wait and try again. You can continue without a model.",
        className:
            "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200",
    },
    malformed: {
        title: "Unexpected provider response",
        description:
            "The provider check returned an unexpected response. Try again; if it persists, re-save the provider in Settings → AI.",
        className:
            "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200",
    },
    configured_unavailable: {
        title: "Configured model not available",
        description:
            "The returned catalogue does not include the configured model. Update the model or provider in Settings → AI.",
        className:
            "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200",
    },
};

// Backend statuses are the source of truth. Fall back to transport/HTTP
// classification only when the payload does not carry one of these.
const PROVIDER_STATUS_KIND: Record<string, ProviderCheckKind> = {
    authentication_failed: "auth",
    usage_limit: "quota",
    unavailable: "unavailable",
    // Older backends used these aliases.
    auth_error: "auth",
    quota_exceeded: "quota",
};

const classifyProviderCheckFailure = (
    httpStatus: number,
    status: string,
    message: string
): ProviderCheckKind => {
    const text = `${status} ${message}`.toLowerCase();
    if (
        httpStatus === 401 ||
        httpStatus === 403 ||
        /auth|unauthor|(invalid|incorrect|expired|rejected)[_\s-]*(api[_\s-]*)?key|api[_\s-]*key[_\s-]*(invalid|incorrect|expired|rejected)|forbidden|permission|credential/.test(text)
    ) {
        return "auth";
    }
    if (
        httpStatus === 402 ||
        httpStatus === 429 ||
        /quota|rate[_\s-]*limit|billing|credit|too many/.test(text)
    ) {
        return "quota";
    }
    if (
        status === "empty" ||
        /no[_\s-]*models?|empty([_\s-]+model)?[_\s-]*catalogue|empty catalogue|model[_\s-]*not[_\s-]*found/.test(text)
    ) {
        return "empty";
    }
    if (
        httpStatus >= 500 ||
        /unavailable|unreachable|refused|timeout|timed out|time out|network|offline|connect/.test(text)
    ) {
        return "unavailable";
    }
    return "unavailable";
};

// POST /api/ai/providers/{id}/test returns
// {success, data: {ok, status, message, model?, model_count?, configured_model_available?, sample_models?}}.
// model_count and configured_model_available are optional on older APIs.
// Only a nonempty sample_models catalogue confirms that models are available;
// it never proves that the configured model itself can run.
const readModelMetadata = (data: any) => {
    const rawCount = data?.model_count;
    const modelCount =
        typeof rawCount === "number" && Number.isFinite(rawCount) && rawCount >= 0
            ? Math.floor(rawCount)
            : null;
    const configuredModel =
        typeof data?.model === "string" && data.model.trim().length > 0
            ? data.model.trim()
            : null;
    const configuredModelAvailable =
        typeof data?.configured_model_available === "boolean"
            ? data.configured_model_available
            : null;
    return { modelCount, configuredModel, configuredModelAvailable };
};

const parseProviderCheckResponse = (
    httpOk: boolean,
    httpStatus: number,
    body: any
): ProviderCheckState => {
    const envelope = body && typeof body === "object" ? body : null;
    const data =
        envelope?.data && typeof envelope.data === "object" && !Array.isArray(envelope.data)
            ? envelope.data
            : null;
    const { modelCount, configuredModel, configuredModelAvailable } = readModelMetadata(data);
    const status = typeof data?.status === "string" ? data.status.toLowerCase() : "";
    // Structured backend failure categories are authoritative even if the
    // envelope did not also set ok/success to false.
    const failed =
        !httpOk ||
        envelope?.success === false ||
        data?.ok === false ||
        Boolean(PROVIDER_STATUS_KIND[status]);

    if (failed) {
        const message =
            typeof data?.message === "string"
                ? data.message
                : typeof envelope?.message === "string"
                    ? envelope.message
                    : typeof body?.detail === "string"
                        ? body.detail
                        : "";
        return {
            kind:
                PROVIDER_STATUS_KIND[status] ??
                classifyProviderCheckFailure(httpStatus, status, message),
            models: [],
            modelCount,
            configuredModel,
        };
    }

    if (!data) {
        return { kind: "malformed", models: [], modelCount: null, configuredModel: null };
    }

    const catalogue = data.sample_models;
    const models = Array.isArray(catalogue)
        ? (catalogue as unknown[])
              .filter((model): model is string => typeof model === "string")
              .map((model) => model.trim())
              .filter((model) => model.length > 0)
        : [];
    const metadata = { modelCount, configuredModel };

    // The backend explicitly says the configured model is not in the catalogue.
    if (configuredModelAvailable === false) {
        return { kind: "configured_unavailable", models, ...metadata };
    }

    if (catalogue === undefined || catalogue === null) {
        // Older APIs may omit sample_models; a positive model_count still
        // confirms catalogue availability without proving the configured model.
        if (modelCount !== null && modelCount > 0) {
            return { kind: "success", models: [], ...metadata };
        }
        return { kind: "empty", models: [], ...metadata };
    }
    if (!Array.isArray(catalogue)) {
        return { kind: "malformed", models: [], ...metadata };
    }
    if (!catalogue.every((model: unknown) => typeof model === "string")) {
        return { kind: "malformed", models: [], ...metadata };
    }

    if (models.length === 0) return { kind: "empty", models: [], ...metadata };
    return { kind: "success", models, ...metadata };
};

export const OnboardingWizard: React.FC<OnboardingWizardProps> = ({
    isOpen,
    onClose,
    user,
    onUpdate,
}) => {
    const router = useRouter();
    const { toast } = useToast();
    const [activeStep, setActiveStep] = useState(0);

    const [profileData, setProfileData] = useState({
        role: user?.specialty || "",
        goal: "",
    });

    // P1.2 — Card A (Ollama) state.
    const [ollamaReachable, setOllamaReachable] = useState<boolean | null>(null);
    const [ollamaInstallUrl, setOllamaInstallUrl] = useState<string>("https://ollama.com/download");
    const [ollamaConnecting, setOllamaConnecting] = useState(false);

    // P1.2 — Card B (API key) state.
    const [apiKeyProvider, setApiKeyProvider] = useState<string>("openai");
    const [apiKeyValue, setApiKeyValue] = useState<string>("");
    const [apiKeySaving, setApiKeySaving] = useState(false);
    const [providerOptions, setProviderOptions] = useState(API_KEY_PROVIDERS);

    // Ready-step provider verification. Saving only stores a provider; the
    // explicit "Check provider" action asks the catalogue endpoint whether the
    // provider can actually serve at least one model.
    const [savedProvider, setSavedProvider] = useState<SavedProvider | null>(null);
    const [providerChecking, setProviderChecking] = useState(false);
    const [providerCheck, setProviderCheck] = useState<ProviderCheckState | null>(null);
    const providerCheckRequestRef = useRef(0);
    const providerCheckBusyRef = useRef(false);

    const resetProviderCheck = () => {
        // Invalidate any in-flight request too, so its result cannot land after
        // the provider changed, the user went back, or the dialog closed.
        providerCheckRequestRef.current += 1;
        providerCheckBusyRef.current = false;
        setProviderChecking(false);
        setProviderCheck(null);
    };

    useEffect(() => {
        if (isOpen) return;
        providerCheckRequestRef.current += 1;
        providerCheckBusyRef.current = false;
        setProviderChecking(false);
        setProviderCheck(null);
    }, [isOpen]);

    const handleClose = () => {
        resetProviderCheck();
        onClose();
    };

    const handleBack = () => {
        resetProviderCheck();
        setActiveStep(Math.max(0, activeStep - 1));
    };

    const handleNext = async () => {
        if (activeStep === steps.length - 1) {
            await completeOnboarding();
            return;
        }
        // Single-step advance. The previous implementation called setActiveStep(1)
        // followed by setActiveStep(2) when activeStep===0, which skipped the
        // Profile step entirely and made step 2 (BYOK fork) unreachable from the UI.
        setActiveStep(activeStep + 1);
    };

    // P1.2 — probe Ollama when the user reaches step 2 so Card A renders the
    // right state (1-click enable vs install-ollama instructions).
    useEffect(() => {
        if (activeStep !== 2 || ollamaReachable !== null) return;
        let cancelled = false;
        (async () => {
            try {
                const token = localStorage.getItem("token");
                const res = await fetch(`${API_BASE}/api/onboarding/probe-ollama`, {
                    headers: token ? { "Authorization": `Bearer ${token}` } : {},
                });
                if (!res.ok) {
                    if (!cancelled) setOllamaReachable(false);
                    return;
                }
                const data = await res.json();
                const reachable = !!(data?.data?.reachable ?? data?.reachable);
                if (!cancelled) {
                    setOllamaReachable(reachable);
                    if (data?.data?.install_url) setOllamaInstallUrl(data.data.install_url);
                }
            } catch {
                if (!cancelled) setOllamaReachable(false);
            }
        })();
        return () => { cancelled = true; };
    }, [activeStep, ollamaReachable]);

    // Fetch the live provider registry when the user reaches step 2 so the
    // dropdown reflects what the backend can actually store. Falls back to
    // the hardcoded seed list on any failure (offline, 401, empty registry).
    useEffect(() => {
        if (activeStep !== 2) return;
        let cancelled = false;
        (async () => {
            try {
                const token = localStorage.getItem("token");
                const res = await fetch(`${API_BASE}/api/ai/providers`, {
                    headers: token ? { "Authorization": `Bearer ${token}` } : {},
                });
                if (!res.ok) return;
                const data = await res.json();
                // GET /api/ai/providers wraps its payload in the standard
                // ApiResponse envelope ({success, data: {providers}}).
                const payload = data?.data?.providers ? data.data : data;
                const dynamic = ((payload?.providers || []) as any[])
                    .filter((r) => r?.provider?.id
                        && r.provider.id !== "ollama" // Card A owns the Ollama path
                        && r.provider.is_active !== false)
                    .map((r) => ({
                        id: r.provider.id as string,
                        label: r.provider.name as string,
                        placeholder: "API key",
                    }));
                if (!cancelled && dynamic.length > 0) {
                    setProviderOptions(dynamic);
                    // Keep the selection valid when the seeded default is absent.
                    setApiKeyProvider((current) =>
                        dynamic.some((p) => p.id === current) ? current : dynamic[0].id
                    );
                }
            } catch {
                // keep seed list
            }
        })();
        return () => { cancelled = true; };
    }, [activeStep]);

    // P1.2 — Card A: store the Ollama provider via the existing keys endpoint.
    // Ollama doesn't need a real secret; we send a placeholder that the BYOK
    // store layer will hash/encrypt exactly like any other key.
    const handleEnableOllama = async () => {
        setOllamaConnecting(true);
        try {
            const token = localStorage.getItem("token");
            const res = await fetch(`${API_BASE}/api/ai/providers/ollama/keys`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    ...(token ? { "Authorization": `Bearer ${token}` } : {}),
                },
                body: JSON.stringify({
                    api_key: "ollama-local-no-key-required",
                    // F4: key_name is the LOOKUP IDENTITY every resolver
                    // (status, chat dispatch) asks for — Settings→AI already
                    // writes "default". The friendly name is a separate
                    // display-only label and is never consulted for lookups.
                    key_name: "default",
                    label: "Ollama (local)",
                    environment: "production",
                }),
            });
            if (!res.ok) {
                const detail = await res.json().catch(() => ({}));
                throw new Error(detail?.detail || `HTTP ${res.status}`);
            }
            toast({
                title: "Ollama connected",
                description:
                    "Ollama is saved. Model availability is not verified yet — use Check provider on the next step if you want to confirm it.",
                variant: "success",
            });
            onUpdate({ onboarding_completed: false, provider_configured: "ollama" });
            resetProviderCheck();
            setSavedProvider({ id: "ollama", label: "Ollama (local)" });
            // Advance to Ready step after a successful connect.
            setActiveStep(3);
        } catch (err: any) {
            toast({
                title: "Could not enable Ollama",
                description: err?.message || "Please try the API key path instead.",
                variant: "error",
            });
        } finally {
            setOllamaConnecting(false);
        }
    };

    // P1.2 — Card B: store the user-provided API key via the existing keys endpoint.
    const handleSaveApiKey = async () => {
        if (apiKeyValue.trim().length < 10) {
            toast({
                title: "Key too short",
                description: "API keys must be at least 10 characters.",
                variant: "error",
            });
            return;
        }
        setApiKeySaving(true);
        try {
            const token = localStorage.getItem("token");
            const res = await fetch(`${API_BASE}/api/ai/providers/${apiKeyProvider}/keys`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    ...(token ? { "Authorization": `Bearer ${token}` } : {}),
                },
                body: JSON.stringify({
                    api_key: apiKeyValue.trim(),
                    // F4: the canonical lookup identity (same value
                    // Settings→AI posts); the friendly "<provider>
                    // (onboarding)" text is stored as a separate label.
                    key_name: "default",
                    label: `${apiKeyProvider} (onboarding)`,
                    environment: "production",
                }),
            });
            if (!res.ok) {
                const detail = await res.json().catch(() => ({}));
                throw new Error(detail?.detail || `HTTP ${res.status}`);
            }
            const savedLabel =
                providerOptions.find((provider) => provider.id === apiKeyProvider)?.label ||
                apiKeyProvider;
            toast({
                title: "API key saved",
                description: `${savedLabel} is saved. Model availability is not verified yet — use Check provider on the next step if you want to confirm it.`,
                variant: "success",
            });
            onUpdate({ onboarding_completed: false, provider_configured: apiKeyProvider });
            resetProviderCheck();
            setSavedProvider({ id: apiKeyProvider, label: savedLabel });
            setApiKeyValue("");
            setActiveStep(3);
        } catch (err: any) {
            toast({
                title: "Failed to save key",
                description: err?.message || "Please verify the key and try again.",
                variant: "error",
            });
        } finally {
            setApiKeySaving(false);
        }
    };

    const handleCheckProvider = async () => {
        if (!savedProvider || providerCheckBusyRef.current) return;

        providerCheckBusyRef.current = true;
        const requestId = providerCheckRequestRef.current + 1;
        providerCheckRequestRef.current = requestId;
        const providerId = savedProvider.id;

        setProviderChecking(true);
        setProviderCheck(null);

        try {
            const token = localStorage.getItem("token");
            const res = await fetch(`${API_BASE}/api/ai/providers/${providerId}/test`, {
                method: "POST",
                headers: token ? { "Authorization": `Bearer ${token}` } : {},
            });

            let body: any = null;
            try {
                body = await res.json();
            } catch {
                body = null;
            }

            if (providerCheckRequestRef.current !== requestId) return;
            setProviderCheck(parseProviderCheckResponse(res.ok, res.status, body));
        } catch {
            if (providerCheckRequestRef.current !== requestId) return;
            setProviderCheck({
                kind: "unavailable",
                models: [],
                modelCount: null,
                configuredModel: null,
            });
        } finally {
            if (providerCheckRequestRef.current === requestId) {
                providerCheckBusyRef.current = false;
                setProviderChecking(false);
            }
        }
    };

    const completeOnboarding = async () => {
        try {
            const token = localStorage.getItem("token") || localStorage.getItem("auth_token");
            const res = await fetch(`${API_BASE}/api/onboarding/update`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    ...(token ? { "Authorization": `Bearer ${token}` } : {})
                },
                body: JSON.stringify({
                    completed: true,
                    step: "completed",
                    // specific profile data could be sent to another endpoint or added to update DTO if backend supported it
                })
            });

            if (res.ok) {
                toast({
                    title: "You're all set!",
                    description: "Welcome to Atom. Let's build something amazing.",
                    variant: "success",
                });
                onUpdate({ onboarding_completed: true });
                resetProviderCheck();
                onClose();
            } else {
                // Surface the failure — previously a non-OK response was
                // silently ignored, so the user clicked "Finish" and nothing
                // happened (e.g. when the token was missing → 401).
                toast({
                    title: "Could not complete onboarding",
                    description: "Please try again. If it persists, refresh and sign in.",
                    variant: "destructive",
                });
            }
        } catch (err) {
            console.error("Failed to update onboarding status", err);
            toast({
                title: "Error",
                description: "Something went wrong. Please try again.",
                variant: "error", // Use 'destructive' if 'error' variant doesn't exist in toast component, checking Toast.tsx showed default/success/error/warning
            });
        }
    };

    return (
        <Dialog open={isOpen} onOpenChange={(open) => !open && handleClose()}>
            <DialogContent className="sm:max-w-[600px]">
                <DialogHeader>
                    <DialogTitle>Welcome to Atom</DialogTitle>
                    <DialogDescription>
                        Bring your data, teach an agent how you work, and review
                        sourced results.
                    </DialogDescription>
                </DialogHeader>

                {/* Stepper Visualization */}
                <div className="flex items-center justify-between mb-8 px-4 mt-4">
                    {steps.map((step, index) => {
                        const isActive = index === activeStep;
                        const isCompleted = index < activeStep;
                        return (
                            <div key={index} className="flex flex-col items-center relative z-10">
                                <div
                                    className={cn(
                                        "w-8 h-8 rounded-full flex items-center justify-center text-sm font-bold border-2 transition-colors duration-200",
                                        isActive ? "border-purple-600 bg-purple-600 text-white" :
                                            isCompleted ? "border-green-500 bg-green-500 text-white" :
                                                "border-gray-200 dark:border-gray-700 text-gray-400"
                                    )}
                                >
                                    {isCompleted ? <FaCheckCircle /> : index + 1}
                                </div>
                                <span className={cn(
                                    "text-xs mt-2 font-medium",
                                    isActive ? "text-purple-600" :
                                        isCompleted ? "text-green-500" : "text-gray-400"
                                )}>
                                    {step.title}
                                </span>
                            </div>
                        );
                    })}
                    {/* Progress Bar Background (Simplified) */}
                    <div className="absolute left-10 right-10 top-[88px] h-[2px] bg-gray-100 dark:bg-gray-800 -z-0 hidden sm:block" />
                </div>

                <div className="min-h-[200px] py-4">
                    {activeStep === 0 && (
                        <div className="flex flex-col items-center text-center space-y-4">
                            <FaRobot className="w-16 h-16 text-purple-600 animate-bounce" />
                            <h2 className="text-2xl font-bold">Hello, {user?.first_name || "there"}!</h2>
                            <p className="text-gray-600 dark:text-gray-400 max-w-md">
                                Atom is a company-data workspace: upload records,
                                teach an agent how they should be read, and ask it
                                to produce results you can review and correct.
                            </p>
                        </div>
                    )}

                    {activeStep === 1 && (
                        <div className="space-y-4 px-4">
                            <div className="space-y-2">
                                <h3 className="text-lg font-semibold">Tell us about yourself</h3>
                                <p className="text-sm text-gray-500 dark:text-gray-400">This helps Atom personalize your experience.</p>
                            </div>

                            <div className="space-y-4">
                                <div className="space-y-2">
                                    <Label htmlFor="role">What is your primary role?</Label>
                                    <Input
                                        id="role"
                                        placeholder="e.g. Developer, Marketer, Founder"
                                        value={profileData.role}
                                        onChange={(e) => setProfileData({ ...profileData, role: e.target.value })}
                                    />
                                </div>

                                <div className="space-y-2">
                                    <Label htmlFor="goal">What work do you want help with first?</Label>
                                    <Input
                                        id="goal"
                                        placeholder="e.g. Read a set of records and summarize the exceptions"
                                        value={profileData.goal}
                                        onChange={(e) => setProfileData({ ...profileData, goal: e.target.value })}
                                    />
                                </div>
                            </div>
                        </div>
                    )}

                    {activeStep === 2 && (
                        <div className="space-y-4 px-4">
                            <div className="space-y-1 text-center">
                                <h3 className="text-xl font-bold">Connect Your Intelligence</h3>
                                <p className="text-sm text-gray-500 dark:text-gray-400">
                                    Pick one to save a provider. Saving stores it; you can verify model availability on the next step. You can change this later in Settings → AI.
                                </p>
                            </div>

                            {/* Card A: Use local Ollama (free, 1-click) */}
                            <div className="rounded-lg border border-gray-200 dark:border-gray-800 p-4">
                                <div className="flex items-start justify-between gap-3">
                                    <div className="flex items-start gap-3 flex-1">
                                        <FaPlug className="w-5 h-5 text-purple-600 mt-0.5" />
                                        <div>
                                            <p className="font-semibold text-sm">Use local Ollama (free)</p>
                                            <p className="text-xs text-muted-foreground mt-1">
                                                No API key, no billing. Runs fully on your machine.
                                            </p>
                                        </div>
                                    </div>
                                    {ollamaReachable === true && (
                                        <span className="shrink-0 inline-flex items-center text-xs rounded-full bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-300 px-2 py-0.5">
                                            <FaCheckCircle className="mr-1" /> Detected
                                        </span>
                                    )}
                                </div>
                                <div className="mt-3">
                                    {ollamaReachable === null && (
                                        <p className="text-xs text-muted-foreground">Checking for Ollama…</p>
                                    )}
                                    {ollamaReachable === true && (
                                        <Button
                                            type="button"
                                            size="sm"
                                            onClick={handleEnableOllama}
                                            disabled={ollamaConnecting}
                                        >
                                            {ollamaConnecting ? "Connecting…" : "Enable Ollama"}
                                        </Button>
                                    )}
                                    {ollamaReachable === false && (
                                        <div className="text-xs text-muted-foreground space-y-1">
                                            <p>Ollama not detected on this machine.</p>
                                            <a
                                                href={ollamaInstallUrl}
                                                target="_blank"
                                                rel="noopener noreferrer"
                                                className="inline-flex items-center text-purple-600 hover:underline"
                                            >
                                                Install Ollama →
                                            </a>
                                            <p className="text-[11px] text-gray-400">
                                                After installing, restart Ollama and refresh this dialog.
                                            </p>
                                        </div>
                                    )}
                                </div>
                            </div>

                            {/* Card B: Enter an API key */}
                            <div className="rounded-lg border border-gray-200 dark:border-gray-800 p-4">
                                <div className="flex items-start gap-3">
                                    <FaKey className="w-5 h-5 text-blue-600 mt-0.5" />
                                    <div className="flex-1">
                                        <p className="font-semibold text-sm">Enter an API key</p>
                                        <p className="text-xs text-muted-foreground mt-1">
                                            Bring your own key — encrypted at rest.
                                        </p>
                                    </div>
                                </div>
                                <div className="mt-3 grid grid-cols-1 sm:grid-cols-[140px_1fr] gap-2">
                                    <select
                                        className="h-9 rounded-md border border-gray-200 dark:border-gray-800 bg-transparent px-2 text-sm"
                                        value={apiKeyProvider}
                                        onChange={(e) => {
                                            resetProviderCheck();
                                            setApiKeyProvider(e.target.value);
                                        }}
                                    >
                                        {providerOptions.map((p) => (
                                            <option key={p.id} value={p.id}>{p.label}</option>
                                        ))}
                                    </select>
                                    <Input
                                        type="password"
                                        placeholder={providerOptions.find(p => p.id === apiKeyProvider)?.placeholder || "API key"}
                                        value={apiKeyValue}
                                        onChange={(e) => setApiKeyValue(e.target.value)}
                                    />
                                </div>
                                <div className="mt-3 flex justify-end">
                                    <Button
                                        type="button"
                                        size="sm"
                                        onClick={handleSaveApiKey}
                                        disabled={apiKeySaving || apiKeyValue.trim().length < 10}
                                    >
                                        {apiKeySaving ? "Saving…" : "Save key & continue"}
                                    </Button>
                                </div>
                            </div>

                            <p className="text-xs text-gray-400 text-center">
                                Prefer to skip? You can configure a provider any time from Settings → AI.
                            </p>
                        </div>
                    )}

                    {activeStep === 3 && (
                        <div className="space-y-4 px-4 text-center">
                            <FaRocket className="w-16 h-16 text-green-500 mx-auto" />
                            <h2 className="text-2xl font-bold">Workspace ready</h2>

                            <div className="rounded-lg border border-gray-200 dark:border-gray-800 p-4 text-left">
                                {savedProvider ? (
                                    <div className="flex items-start justify-between gap-3">
                                        <div className="min-w-0">
                                            <p
                                                className="text-sm"
                                                role="status"
                                                aria-live="polite"
                                            >
                                                <span className="font-medium">
                                                    {savedProvider.label}
                                                </span>{" "}
                                                <span>
                                                    {providerCheck
                                                        ? PROVIDER_CHECK_COPY[providerCheck.kind].title
                                                        : "Saved — not verified"}
                                                </span>
                                                {providerCheck?.kind ===
                                                    "configured_unavailable" &&
                                                    providerCheck.configuredModel && (
                                                        <span className="ml-1 font-mono text-[11px] text-muted-foreground">
                                                            ({providerCheck.configuredModel})
                                                        </span>
                                                    )}
                                            </p>
                                            <p className="mt-1 text-xs text-muted-foreground break-words">
                                                {providerCheck
                                                    ? PROVIDER_CHECK_COPY[providerCheck.kind]
                                                          .description
                                                    : "Saving stores the provider; it does not confirm that any models are available."}
                                                {providerCheck?.kind === "success" && (
                                                    <>
                                                        {providerCheck.modelCount !== null &&
                                                            providerCheck.modelCount > 0 && (
                                                            <>
                                                                {" "}
                                                                {providerCheck.modelCount} models
                                                                in the catalogue.
                                                            </>
                                                        )}
                                                        {providerCheck.models.length > 0 && (
                                                            <>
                                                                {" "}
                                                                Catalogue sample:{" "}
                                                                {providerCheck.models
                                                                    .slice(0, 5)
                                                                    .join(", ")}
                                                                {providerCheck.models.length >
                                                                5
                                                                    ? ` +${providerCheck.models.length - 5} more`
                                                                    : ""}
                                                                .
                                                            </>
                                                        )}
                                                    </>
                                                )}
                                                {providerCheck?.kind ===
                                                    "configured_unavailable" && (
                                                    <>
                                                        {" "}
                                                        <a
                                                            href="/settings/ai"
                                                            className="text-purple-600 hover:underline"
                                                        >
                                                            Open Settings → AI
                                                        </a>
                                                        .
                                                    </>
                                                )}
                                            </p>
                                        </div>
                                        <Button
                                            type="button"
                                            size="sm"
                                            onClick={handleCheckProvider}
                                            disabled={providerChecking}
                                            className="shrink-0"
                                        >
                                            {providerChecking
                                                ? "Checking…"
                                                : providerCheck
                                                    ? "Check again"
                                                    : "Check provider"}
                                        </Button>
                                    </div>
                                ) : (
                                    <>
                                        <p className="text-sm">No AI provider is saved.</p>
                                        <p className="mt-1 text-xs text-muted-foreground">
                                            You can continue without a model and add one later
                                            in Settings → AI.
                                        </p>
                                    </>
                                )}
                            </div>

                            <p className="text-xs text-gray-500 dark:text-gray-400">
                                The local sample needs no model.{" "}
                                <a
                                    href={FIRST_USE_GUIDE_URL}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="text-purple-600 hover:underline"
                                >
                                    Read the first-use guide
                                </a>
                                .
                            </p>
                        </div>
                    )}
                </div>

                <DialogFooter className="flex justify-between sm:justify-between w-full">
                    <Button
                        variant="ghost"
                        onClick={handleBack}
                        disabled={activeStep === 0}
                        className={activeStep === 0 ? "invisible" : ""}
                    >
                        Back
                    </Button>
                    <Button onClick={handleNext}>
                        {activeStep === steps.length - 1 ? "Start Automating" : "Next"}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
};
