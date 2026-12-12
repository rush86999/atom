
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

type OllamaProbeKind =
    | "available"
    | "empty"
    | "unreadable"
    | "unavailable";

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
            "The catalogue lists models the provider offers. This does not measure task quality or confirm the configured model will run. No task or inference was run.",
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
            "The provider check returned an unexpected response. Try again. If it persists, re-save the provider in Settings → AI.",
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

    // A confirmed configured model is a vetted selector option even when the
    // short catalogue sample omits it. Unknown availability never adds it.
    const vettedModels =
        configuredModelAvailable === true &&
        configuredModel &&
        !models.includes(configuredModel)
            ? [...models, configuredModel]
            : models;

    if (catalogue === undefined || catalogue === null) {
        // Older APIs may omit sample_models; a positive model_count still
        // confirms catalogue availability without proving the configured model.
        if (vettedModels.length > 0 || (modelCount !== null && modelCount > 0)) {
            return { kind: "success", models: vettedModels, ...metadata };
        }
        return { kind: "empty", models: [], ...metadata };
    }
    if (!Array.isArray(catalogue)) {
        return { kind: "malformed", models: [], ...metadata };
    }
    if (!catalogue.every((model: unknown) => typeof model === "string")) {
        return { kind: "malformed", models: [], ...metadata };
    }

    if (vettedModels.length === 0) return { kind: "empty", models: [], ...metadata };
    return { kind: "success", models: vettedModels, ...metadata };
};

type StarterCheckKind =
    | "passed"
    | "wrong_answer"
    | "route_mismatch"
    | "unavailable"
    | "refused"
    | "timeout"
    | "malformed";

interface StarterCheckResult {
    kind: StarterCheckKind;
    provider: string | null;
    model: string | null;
}

const STARTER_CHECK_COPY: Record<
    StarterCheckKind,
    { title: string; description: string; className: string }
> = {
    passed: {
        title: "Sample passed",
        description:
            "One synthetic sample passed. This does not qualify a task or verify other settings. Before sending a draft, review each fact against its source.",
        className:
            "border-green-200 bg-green-50 text-green-900 dark:border-green-900 dark:bg-green-950/40 dark:text-green-200",
    },
    wrong_answer: {
        title: "Sample did not pass",
        description:
            "The model replied but the answer did not match the sample.",
        className:
            "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200",
    },
    route_mismatch: {
        title: "Sample routed elsewhere",
        description:
            "The response did not come from the selected provider and model. Try again, or re-save the provider in Settings → AI.",
        className:
            "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200",
    },
    unavailable: {
        title: "Sample check unavailable",
        description:
            "The provider could not be reached. Confirm it is running, check your network, and try again.",
        className:
            "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200",
    },
    refused: {
        title: "Sample check refused",
        description:
            "The provider declined the sample request. Check provider access or quota in Settings → AI, then try again.",
        className:
            "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200",
    },
    timeout: {
        title: "Sample check timed out",
        description:
            "Model did not answer in time. If it is warming up, try again when ready.",
        className:
            "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200",
    },
    malformed: {
        title: "Unexpected sample response",
        description:
            "The provider answered, but this model did not return the requested structured sample. Choose a different model, or review the provider in Settings → AI.",
        className:
            "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200",
    },
};

const STARTER_FAILURE_STATUS: Record<string, StarterCheckKind> = {
    wrong_answer: "wrong_answer",
    route_mismatch: "route_mismatch",
    unavailable: "unavailable",
    refused: "refused",
    timeout: "timeout",
    // A successful wire response whose structured sample was unusable.
    malformed_response: "malformed",
    malformed: "malformed",
};

// POST /api/ai/providers/{id}/starter-check returns
// {success, data: {status, passed, provider, model}, message}.
// A pass is shown only when the complete envelope is positive and the
// returned provider/model exactly match what was requested. Backend message
// text is never surfaced; failures map to fixed, actionable recovery copy.
const parseStarterCheckResponse = (
    httpOk: boolean,
    providerId: string,
    modelId: string,
    body: any
): StarterCheckResult => {
    const envelope = body && typeof body === "object" ? body : null;
    const data =
        envelope?.data && typeof envelope.data === "object" && !Array.isArray(envelope.data)
            ? envelope.data
            : null;
    const status = typeof data?.status === "string" ? data.status.trim().toLowerCase() : "";
    const provider = typeof data?.provider === "string" ? data.provider.trim() : null;
    const model = typeof data?.model === "string" ? data.model.trim() : null;
    const passed = data?.passed === true;

    if (
        httpOk &&
        envelope?.success === true &&
        passed &&
        status === "passed" &&
        provider === providerId &&
        model === modelId
    ) {
        return { kind: "passed", provider, model };
    }

    if (
        data &&
        envelope?.success === true &&
        passed &&
        (provider !== providerId || model !== modelId)
    ) {
        return { kind: "route_mismatch", provider, model };
    }

    const statusKind = STARTER_FAILURE_STATUS[status];
    if (statusKind) return { kind: statusKind, provider, model };
    if (!httpOk) return { kind: "unavailable", provider, model };
    // Anything else that is not a complete, exact pass gets generic recovery.
    return { kind: "malformed", provider, model };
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
    const [ollamaStatus, setOllamaStatus] = useState<OllamaProbeKind | null>(null);
    const [ollamaInstallUrl, setOllamaInstallUrl] = useState<string>("https://ollama.com/download");
    const [ollamaConnecting, setOllamaConnecting] = useState(false);
    const ollamaProbeRequestRef = useRef(0);
    const ollamaProbeBusyRef = useRef(false);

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

    // Optional starter sample check. Nothing runs until the user picks a
    // vetted model and explicitly asks for one sample.
    const [starterModel, setStarterModel] = useState<string>("");
    const [starterChecking, setStarterChecking] = useState(false);
    const [starterResult, setStarterResult] = useState<StarterCheckResult | null>(null);
    const starterCheckRequestRef = useRef(0);
    const starterCheckBusyRef = useRef(false);

    const resetStarterCheck = () => {
        // Invalidate any in-flight sample too, so its result cannot land after
        // the model/provider changed, the user went back, or the dialog closed.
        starterCheckRequestRef.current += 1;
        starterCheckBusyRef.current = false;
        setStarterChecking(false);
        setStarterResult(null);
        setStarterModel("");
    };

    const resetProviderCheck = () => {
        // Invalidate any in-flight request too, so its result cannot land after
        // the provider changed, the user went back, or the dialog closed.
        providerCheckRequestRef.current += 1;
        providerCheckBusyRef.current = false;
        setProviderChecking(false);
        setProviderCheck(null);
        resetStarterCheck();
    };

    const resetOllamaProbe = () => {
        // Invalidate any in-flight probe too, so a stale result cannot re-enable
        // the card after the user leaves Connect or closes the wizard.
        ollamaProbeRequestRef.current += 1;
        ollamaProbeBusyRef.current = false;
        setOllamaStatus(null);
    };

    useEffect(() => {
        if (isOpen) return;
        providerCheckRequestRef.current += 1;
        providerCheckBusyRef.current = false;
        setProviderChecking(false);
        setProviderCheck(null);
        resetStarterCheck();
    }, [isOpen]);

    const handleClose = () => {
        resetOllamaProbe();
        resetProviderCheck();
        onClose();
    };

    const handleBack = () => {
        resetProviderCheck();
        setActiveStep(Math.max(0, activeStep - 1));
    };

    // Same transition as skipping Connect: no provider is saved or tested.
    const handleContinueWithSample = () => {
        resetProviderCheck();
        setActiveStep(3);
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

    const probeOllama = async () => {
        if (ollamaProbeBusyRef.current) return;

        ollamaProbeBusyRef.current = true;
        const requestId = ollamaProbeRequestRef.current + 1;
        ollamaProbeRequestRef.current = requestId;
        setOllamaStatus(null);

        try {
            const token = localStorage.getItem("token");
            const res = await fetch(
                `${API_BASE}/api/onboarding/probe-ollama?include_models=true`,
                { headers: token ? { "Authorization": `Bearer ${token}` } : {} }
            );
            if (ollamaProbeRequestRef.current !== requestId) return;
            if (!res.ok) {
                setOllamaStatus("unavailable");
                return;
            }

            let body: any = null;
            try {
                body = await res.json();
            } catch {
                body = null;
            }
            if (ollamaProbeRequestRef.current !== requestId) return;

            const payload =
                body?.data && typeof body.data === "object" ? body.data : body;
            if (typeof payload?.install_url === "string" && payload.install_url) {
                setOllamaInstallUrl(payload.install_url);
            }

            const modelStatus =
                typeof payload?.model_status === "string"
                    ? payload.model_status.trim().toLowerCase()
                    : "";
            if (modelStatus) {
                if (modelStatus === "available") setOllamaStatus("available");
                else if (modelStatus === "empty") setOllamaStatus("empty");
                else if (modelStatus === "unreadable") setOllamaStatus("unreadable");
                else setOllamaStatus("unavailable");
                return;
            }

            // Older APIs only report reachability.
            setOllamaStatus(payload?.reachable ? "available" : "unavailable");
        } catch {
            if (ollamaProbeRequestRef.current !== requestId) return;
            setOllamaStatus("unavailable");
        } finally {
            if (ollamaProbeRequestRef.current === requestId) {
                ollamaProbeBusyRef.current = false;
            }
        }
    };

    // P1.2 — probe Ollama when the user reaches step 2 so Card A renders the
    // right state (1-click enable, model guidance, or install instructions).
    useEffect(() => {
        if (!isOpen || activeStep !== 2) {
            resetOllamaProbe();
            return;
        }
        if (ollamaStatus !== null) return;
        void probeOllama();
        return () => {
            ollamaProbeRequestRef.current += 1;
            ollamaProbeBusyRef.current = false;
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [isOpen, activeStep, ollamaStatus]);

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

        resetStarterCheck();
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
            const nextCheck = parseProviderCheckResponse(res.ok, res.status, body);
            setProviderCheck(nextCheck);
            // Only catalogue models are selectable. The configured model is
            // offered only if it is already a confirmed member of that list.
            const confirmedConfigured =
                nextCheck.configuredModel &&
                nextCheck.models.includes(nextCheck.configuredModel)
                    ? nextCheck.configuredModel
                    : null;
            setStarterModel(
                nextCheck.models.length > 0
                    ? confirmedConfigured ?? nextCheck.models[0]
                    : ""
            );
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

    const handleStarterModelChange = (modelId: string) => {
        // A new selection invalidates any prior or in-flight sample result.
        resetStarterCheck();
        setStarterModel(modelId);
    };

    const handleRunStarterCheck = async () => {
        if (!savedProvider || providerCheckBusyRef.current || starterCheckBusyRef.current) return;

        const modelId = starterModel;
        // Only IDs from the explicitly fetched catalogue are allowed.
        if (!modelId || !providerCheck?.models.includes(modelId)) return;

        const providerId = savedProvider.id;
        starterCheckBusyRef.current = true;
        const requestId = starterCheckRequestRef.current + 1;
        starterCheckRequestRef.current = requestId;

        setStarterChecking(true);
        setStarterResult(null);

        try {
            const token = localStorage.getItem("token");
            const res = await fetch(
                `${API_BASE}/api/ai/providers/${providerId}/starter-check`,
                {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        ...(token ? { "Authorization": `Bearer ${token}` } : {}),
                    },
                    body: JSON.stringify({ model_id: modelId, confirm: true }),
                }
            );

            let body: any = null;
            try {
                body = await res.json();
            } catch {
                body = null;
            }

            if (starterCheckRequestRef.current !== requestId) return;
            setStarterResult(
                parseStarterCheckResponse(res.ok, providerId, modelId, body)
            );
        } catch {
            if (starterCheckRequestRef.current !== requestId) return;
            setStarterResult({
                kind: "unavailable",
                provider: null,
                model: null,
            });
        } finally {
            if (starterCheckRequestRef.current === requestId) {
                starterCheckBusyRef.current = false;
                setStarterChecking(false);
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
                    description:
                        "Your onboarding choices are saved. You can add or change providers in Settings → AI.",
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

    const starterModels = Array.from(new Set(providerCheck?.models ?? []));
    const showStarterCheck = Boolean(savedProvider && starterModels.length > 0);
    const starterCopy = starterResult ? STARTER_CHECK_COPY[starterResult.kind] : null;
    const showWrongAnswerRecovery = starterResult?.kind === "wrong_answer";
    const showLocalStarterRecovery =
        savedProvider?.id === "ollama" &&
        starterResult !== null &&
        starterResult.kind !== "passed" &&
        starterResult.kind !== "wrong_answer";

    return (
        <Dialog open={isOpen} onOpenChange={(open) => !open && handleClose()}>
            <DialogContent className="sm:max-w-[600px] max-h-[90dvh] overflow-y-auto">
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
                                Atom is a company-data workspace. Upload records,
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
                                    Start with the bundled sample, or save a provider you control.
                                    Saving stores the provider. You can check model availability on
                                    the next step and change this later in Settings → AI.
                                </p>
                            </div>

                            {/* Fastest path: the bundled sample needs no key or model. */}
                            <div className="rounded-lg border border-purple-200 bg-purple-50/60 p-4 dark:border-purple-900 dark:bg-purple-950/20">
                                <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                                    <div>
                                        <p className="font-semibold text-sm">
                                            Start with the bundled sample
                                        </p>
                                        <p className="mt-1 text-xs text-muted-foreground">
                                            No key or model needed. From your checkout, run{" "}
                                            <code className="rounded bg-purple-100 px-1 py-0.5 font-mono text-[11px] dark:bg-purple-950">
                                                make sample
                                            </code>{" "}
                                            separately, then open Assignments and check the
                                            quote total is 232,990.00. It never sends anything.
                                        </p>
                                    </div>
                                    <Button
                                        type="button"
                                        size="sm"
                                        onClick={handleContinueWithSample}
                                        className="shrink-0"
                                    >
                                        Set up without a model
                                    </Button>
                                </div>
                            </div>

                            {/* Card A: installed local models via Ollama */}
                            <div className="rounded-lg border border-gray-200 dark:border-gray-800 p-4">
                                <div className="flex items-start justify-between gap-3">
                                    <div className="flex items-start gap-3 flex-1">
                                        <FaPlug className="w-5 h-5 text-purple-600 mt-0.5" />
                                        <div>
                                            <p className="font-semibold text-sm">
                                                Use installed local models (Ollama)
                                            </p>
                                            <p className="text-xs text-muted-foreground mt-1">
                                                Use only models already installed and permitted on
                                                this machine. Availability is checked. Quality can
                                                vary.
                                            </p>
                                        </div>
                                    </div>
                                    {ollamaStatus === "available" && (
                                        <span className="shrink-0 inline-flex items-center text-xs rounded-full bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-300 px-2 py-0.5">
                                            <FaCheckCircle className="mr-1" /> Detected
                                        </span>
                                    )}
                                </div>
                                <div className="mt-3" aria-live="polite">
                                    {ollamaStatus === null && (
                                        <p className="text-xs text-muted-foreground">Checking for Ollama…</p>
                                    )}
                                    {ollamaStatus === "available" && (
                                        <Button
                                            type="button"
                                            size="sm"
                                            onClick={handleEnableOllama}
                                            disabled={ollamaConnecting}
                                        >
                                            {ollamaConnecting ? "Connecting…" : "Enable Ollama"}
                                        </Button>
                                    )}
                                    {ollamaStatus === "empty" && (
                                        <div className="text-xs text-muted-foreground space-y-2">
                                            <p>
                                                Ollama is running, but no compatible model is installed. Install a compatible model first, then check again.
                                            </p>
                                            <Button type="button" size="sm" onClick={probeOllama}>
                                                Check again
                                            </Button>
                                        </div>
                                    )}
                                    {ollamaStatus === "unreadable" && (
                                        <div className="text-xs text-muted-foreground space-y-2">
                                            <p>
                                                Ollama responded, but Atom could not list its models. Check model storage or restart Ollama — reconnect external model storage if applicable — then check again. You can also continue without a model using the bundled sample.
                                            </p>
                                            <Button type="button" size="sm" onClick={probeOllama}>
                                                Check again
                                            </Button>
                                        </div>
                                    )}
                                    {ollamaStatus === "unavailable" && (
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
                                                After installing, restart Ollama and check again.
                                            </p>
                                            <Button type="button" size="sm" onClick={probeOllama}>
                                                Check again
                                            </Button>
                                        </div>
                                    )}
                                </div>
                            </div>

                            {/* Card B: Enter an API key */}
                            <div className="rounded-lg border border-gray-200 dark:border-gray-800 p-4">
                                <div className="flex items-start gap-3">
                                    <FaKey className="w-5 h-5 text-blue-600 mt-0.5" />
                                    <div className="flex-1">
                                        <p className="font-semibold text-sm">
                                            Enter an API key
                                        </p>
                                        <p className="text-xs text-muted-foreground mt-1">
                                            For demanding drafts, use only a provider approved for
                                            your data. Usage may incur provider costs. Keys are
                                            encrypted at rest.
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
                                    <>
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
                                                    : "Saving stores the provider. It does not confirm that any models are available."}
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
                                                                Catalogue sample includes{" "}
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

                                    {showStarterCheck && (
                                        <div className="mt-4 space-y-2 border-t border-gray-200 pt-3 dark:border-gray-800">
                                            <Label htmlFor="starter-model">
                                                Model for the sample check
                                            </Label>
                                            <select
                                                id="starter-model"
                                                className="h-9 w-full rounded-md border border-gray-200 dark:border-gray-800 bg-transparent px-2 text-sm"
                                                value={starterModel}
                                                onChange={(e) =>
                                                    handleStarterModelChange(
                                                        e.target.value
                                                    )
                                                }
                                                disabled={starterChecking}
                                            >
                                                {starterModels.map((modelId) => (
                                                    <option key={modelId} value={modelId}>
                                                        {modelId}
                                                    </option>
                                                ))}
                                            </select>
                                            <p className="text-xs text-muted-foreground">
                                                This sends one synthetic request to the
                                                selected provider, {savedProvider.label},
                                                and may incur provider usage. It needs no
                                                user data.
                                            </p>
                                            <Button
                                                type="button"
                                                size="sm"
                                                onClick={handleRunStarterCheck}
                                                disabled={
                                                    starterChecking || !starterModel
                                                }
                                            >
                                                {starterChecking
                                                    ? "Running sample check…"
                                                    : "Run one sample check"}
                                            </Button>
                                            {starterResult && starterCopy && (
                                                <div
                                                    role="status"
                                                    aria-live="polite"
                                                    className={cn(
                                                        "mt-2 rounded-md border p-3 text-left",
                                                        starterCopy.className
                                                    )}
                                                >
                                                    <p className="text-sm font-medium">
                                                        {starterCopy.title}
                                                    </p>
                                                    <p className="mt-1 text-xs">
                                                        {starterCopy.description}
                                                    </p>
                                                    {showWrongAnswerRecovery && (
                                                        <p className="mt-2 text-xs">
                                                            {savedProvider?.id === "ollama" ? (
                                                                <>
                                                                    Choose another installed model
                                                                    above, add an approved API provider in{" "}
                                                                    <a
                                                                        href="/settings/ai"
                                                                        className="underline"
                                                                    >
                                                                        Settings → AI
                                                                    </a>{" "}
                                                                    if your data policy permits, or finish
                                                                    setup to use the bundled sample.
                                                                </>
                                                            ) : (
                                                                <>
                                                                    Choose another model above, or review
                                                                    the provider in{" "}
                                                                    <a
                                                                        href="/settings/ai"
                                                                        className="underline"
                                                                    >
                                                                        Settings → AI
                                                                    </a>{" "}
                                                                    and try again.
                                                                </>
                                                            )}
                                                        </p>
                                                    )}
                                                    {showLocalStarterRecovery && (
                                                        <p className="mt-2 text-xs">
                                                            Choose another installed model
                                                            above, add an approved API provider in{" "}
                                                            <a
                                                                href="/settings/ai"
                                                                className="underline"
                                                            >
                                                                Settings → AI
                                                            </a>{" "}
                                                            if your data policy permits, or finish
                                                            setup to use the bundled sample.
                                                        </p>
                                                    )}
                                                </div>
                                            )}
                                        </div>
                                    )}
                                    </>
                                ) : (
                                    <>
                                        <p className="text-sm">No AI provider is saved.</p>
                                        <p className="mt-1 text-xs text-muted-foreground">
                                            The bundled sample works without a model. You can add a
                                            provider later in Settings → AI.
                                        </p>
                                    </>
                                )}
                            </div>

                            <p className="text-xs text-gray-500 dark:text-gray-400">
                                Try the sample quote. From your checkout, run{" "}
                                <code className="rounded bg-gray-100 px-1 py-0.5 font-mono text-[11px] dark:bg-gray-800">
                                    make sample
                                </code>{" "}
                                separately, then open Assignments and check the quote total
                                is 232,990.00. It never sends anything.{" "}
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

                <DialogFooter className="flex w-full flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                    <Button
                        variant="ghost"
                        onClick={handleBack}
                        disabled={activeStep === 0}
                        className={activeStep === 0 ? "invisible" : ""}
                    >
                        Back
                    </Button>
                    <div className="flex flex-col items-end gap-1 sm:flex-row sm:items-center sm:gap-3">
                        {activeStep === steps.length - 1 && (
                            <p className="max-w-[260px] text-right text-xs text-muted-foreground">
                                Finishing setup saves your choices. It does not run or send
                                anything.
                            </p>
                        )}
                        <Button onClick={handleNext}>
                            {activeStep === steps.length - 1
                                ? "Start Automating"
                                : "Next"}
                        </Button>
                    </div>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
};
