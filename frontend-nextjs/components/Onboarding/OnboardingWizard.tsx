
import React, { useEffect, useRef, useState } from "react";
import { useRouter } from "next/router";
import { ModelTaskCheck } from "@/components/Onboarding/ModelTaskCheck";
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
import { ProviderUsageNote } from "@/components/Onboarding/ProviderUsageNote";
import { cn } from "../../lib/utils";
import {
    initialSampleModel,
    SAMPLE_MODEL_UNCONFIRMED_GUIDANCE,
    STARTER_SELECTION_REQUIRED_GUIDANCE,
    STARTER_SUGGESTION_GUIDANCE,
    parseProviderCheckResponse,
    parseStarterCheckResponse,
    starterCheckCopyForProvider,
    starterRecoveryModel,
    PROVIDER_CHECK_COPY,
    StarterCheckResult,
    ProviderCheckState,
} from "@/lib/provider-checks";
import { createBrowserSample } from "@/lib/browser-sample";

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
interface ProviderOption {
    id: string;
    label: string;
    placeholder: string;
    model: string | null;
}

// Placeholder selector values used by some registry entries; they are not
// concrete model IDs and must never be shown as the configured model.
// Match exact lowercased names only — never prefix-match real model IDs.
const PLACEHOLDER_MODEL_NAMES = new Set([
    "auto",
    "automatic",
    "default",
    "any",
    "*",
    "latest",
    "current",
    "router",
    "smart",
    "none",
    "null",
    "default_model",
    "unknown",
    "undefined",
    "n/a",
    "na",
    "placeholder",
    "model",
    "default-model",
    "auto/default",
    "auto_model",
]);

const readConfiguredModel = (value: unknown): string | null => {
    if (typeof value !== "string") return null;
    const model = value.trim();
    if (!model) return null;
    if (/[\u0000-\u001f\u007f]/.test(model)) return null;
    if (!/[a-z0-9]/i.test(model)) return null;
    if (PLACEHOLDER_MODEL_NAMES.has(model.toLowerCase())) return null;
    return model;
};

const API_KEY_PROVIDERS: ProviderOption[] = [
    { id: "openai", label: "OpenAI", placeholder: "sk-...", model: null },
    { id: "openrouter", label: "OpenRouter", placeholder: "sk-or-...", model: null },
    { id: "anthropic", label: "Anthropic", placeholder: "sk-ant-...", model: null },
    { id: "deepseek", label: "DeepSeek", placeholder: "sk-...", model: null },
    { id: "glm", label: "GLM (z.ai)", placeholder: "...", model: null },
];

// The bundled local sample works without a model. This points at the
// project README's first-use section; keep the anchor in sync with the README.
const FIRST_USE_GUIDE_URL =
    "https://github.com/rush86999/atom#try-atom-locally";

const API_PROVIDER_SECTION_ID = "api-provider";

const OLLAMA_PLANNER_PREP_ERROR =
    "The local spreadsheet planner could not be prepared. Try again, continue without a model, or use an approved API provider.";

interface SavedProvider {
    id: string;
    label: string;
}

type OllamaProbeKind =
    | "available"
    | "empty"
    | "unreadable"
    | "unavailable";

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
    const [ollamaRuntimeStatus, setOllamaRuntimeStatus] = useState<"idle" | "running" | "unknown" | null>(null);
    const [ollamaPlannerStatus, setOllamaPlannerStatus] = useState<"cold" | "ready" | null>(null);
    const [ollamaPlannerPreparing, setOllamaPlannerPreparing] = useState(false);
    const [ollamaPlannerError, setOllamaPlannerError] = useState<string | null>(null);
    const ollamaPlannerRequestRef = useRef(0);
    const ollamaPlannerBusyRef = useRef(false);

    // P1.2 — Card B (API key) state.
    const [apiKeyProvider, setApiKeyProvider] = useState<string>("openai");
    const [apiKeyValue, setApiKeyValue] = useState<string>("");
    const [apiKeySaving, setApiKeySaving] = useState(false);
    const [providerOptions, setProviderOptions] =
        useState<ProviderOption[]>(API_KEY_PROVIDERS);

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

    // Optional in-browser sample document. Nothing is created until the user
    // explicitly asks for it on the Ready step.
    const [sampleCreating, setSampleCreating] = useState(false);
    const [sampleOpening, setSampleOpening] = useState(false);
    const [sampleRunId, setSampleRunId] = useState<string | null>(null);
    const [sampleError, setSampleError] = useState(false);
    const [completing, setCompleting] = useState(false);
    const sampleCreateRequestRef = useRef(0);
    const sampleCreateBusyRef = useRef(false);
    const sampleOpenRequestRef = useRef(0);
    const sampleOpenBusyRef = useRef(false);
    const completingBusyRef = useRef(false);
    const dialogOpenRef = useRef(isOpen);

    const resetSampleCreation = () => {
        // Invalidate any in-flight create/open request too, so a late result
        // cannot reappear or navigate after the user goes back or closes.
        sampleCreateRequestRef.current += 1;
        sampleCreateBusyRef.current = false;
        sampleOpenRequestRef.current += 1;
        sampleOpenBusyRef.current = false;
        setSampleCreating(false);
        setSampleOpening(false);
        setSampleError(false);
        setSampleRunId(null);
    };

    const sampleBusy = sampleCreating || sampleOpening || completing;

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
        ollamaPlannerRequestRef.current += 1;
        ollamaPlannerBusyRef.current = false;
        setOllamaStatus(null);
        setOllamaPlannerStatus(null);
        setOllamaPlannerPreparing(false);
        setOllamaPlannerError(null);
    };

    useEffect(() => {
        dialogOpenRef.current = isOpen;
        if (isOpen) return;
        providerCheckRequestRef.current += 1;
        providerCheckBusyRef.current = false;
        setProviderChecking(false);
        setProviderCheck(null);
        resetStarterCheck();
        resetSampleCreation();
    }, [isOpen]);

    const handleClose = () => {
        dialogOpenRef.current = false;
        resetOllamaProbe();
        resetProviderCheck();
        resetSampleCreation();
        onClose();
    };

    const handleBack = () => {
        if (sampleBusy) return;
        resetProviderCheck();
        resetSampleCreation();
        setActiveStep(Math.max(0, activeStep - 1));
    };

    // Same transition as skipping Connect: no provider is saved or tested.
    const handleContinueWithSample = () => {
        resetProviderCheck();
        setActiveStep(3);
    };

    const focusApiProviderSection = () => {
        const section = document.getElementById(API_PROVIDER_SECTION_ID);
        section?.focus();
        section?.scrollIntoView?.({ block: "nearest" });
    };

    const handleNext = async () => {
        if (sampleBusy) return;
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
        // A reprobe invalidates any in-flight planner preparation so its stale
        // result cannot overwrite the fresh status.
        ollamaPlannerRequestRef.current += 1;
        ollamaPlannerBusyRef.current = false;
        setOllamaStatus(null);
        setOllamaRuntimeStatus(null);
        setOllamaPlannerStatus(null);
        setOllamaPlannerPreparing(false);
        setOllamaPlannerError(null);

        try {
            const token = localStorage.getItem("token");
            const res = await fetch(
                `${API_BASE}/api/onboarding/probe-ollama?include_models=true&include_runtime=true`,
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

            const runtimeStatus =
                typeof payload?.runtime_status === "string"
                    ? payload.runtime_status.trim().toLowerCase()
                    : "";
            if (runtimeStatus === "idle") setOllamaRuntimeStatus("idle");
            else if (runtimeStatus === "running") setOllamaRuntimeStatus("running");
            else if (runtimeStatus === "unknown") setOllamaRuntimeStatus("unknown");
            else setOllamaRuntimeStatus(null);

            const plannerStatus =
                typeof payload?.planner_status === "string"
                    ? payload.planner_status.trim().toLowerCase()
                    : "";
            if (plannerStatus === "cold") setOllamaPlannerStatus("cold");
            else if (plannerStatus === "ready") setOllamaPlannerStatus("ready");
            else setOllamaPlannerStatus(null);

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

    const prepareOllamaPlanner = async () => {
        if (ollamaPlannerBusyRef.current) return;

        ollamaPlannerBusyRef.current = true;
        const requestId = ollamaPlannerRequestRef.current + 1;
        ollamaPlannerRequestRef.current = requestId;
        setOllamaPlannerPreparing(true);
        setOllamaPlannerError(null);

        try {
            const token = localStorage.getItem("token");
            const res = await fetch(
                `${API_BASE}/api/onboarding/prepare-ollama-planner`,
                {
                    method: "POST",
                    headers: token ? { "Authorization": `Bearer ${token}` } : {},
                }
            );
            if (ollamaPlannerRequestRef.current !== requestId) return;

            let body: any = null;
            try {
                body = await res.json();
            } catch {
                body = null;
            }
            if (ollamaPlannerRequestRef.current !== requestId) return;

            const data =
                body?.data && typeof body.data === "object" ? body.data : null;
            const plannerStatus =
                typeof data?.planner_status === "string"
                    ? data.planner_status.trim().toLowerCase()
                    : "";
            if (res.ok && plannerStatus === "ready") {
                setOllamaPlannerStatus("ready");
                setOllamaPlannerError(null);
            } else {
                setOllamaPlannerError(OLLAMA_PLANNER_PREP_ERROR);
            }
        } catch {
            if (ollamaPlannerRequestRef.current !== requestId) return;
            setOllamaPlannerError(OLLAMA_PLANNER_PREP_ERROR);
        } finally {
            if (ollamaPlannerRequestRef.current === requestId) {
                ollamaPlannerBusyRef.current = false;
                setOllamaPlannerPreparing(false);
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
            ollamaPlannerRequestRef.current += 1;
            ollamaPlannerBusyRef.current = false;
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
                        model: readConfiguredModel(r.provider.model),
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
            const nextCheck = parseProviderCheckResponse(res.ok, res.status, body, providerId);
            setProviderCheck(nextCheck);
            // Only catalogue models are selectable. The configured model is
            // offered only if it is already a confirmed member of that list.
            // When the configured model is unavailable, don't silently pick a
            // different default for the optional sample.
            setStarterModel(initialSampleModel(nextCheck));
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

    const completeOnboarding = async (redirectRunId?: string) => {
        if (completingBusyRef.current) return false;
        completingBusyRef.current = true;
        setCompleting(true);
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
                // The dialog may have been closed while this request was in
                // flight. Do not update or navigate from a stale response.
                if (!dialogOpenRef.current) return false;
                toast({
                    title: "You're all set!",
                    description:
                        "Your onboarding choices are saved. You can add or change providers in Settings → AI.",
                    variant: "success",
                });
                onUpdate({ onboarding_completed: true });
                resetProviderCheck();
                if (redirectRunId) {
                    await router.push(
                        `/assignments?run=${encodeURIComponent(redirectRunId)}`
                    );
                    if (dialogOpenRef.current) onClose();
                } else {
                    onClose();
                }
                return true;
            }

            // Surface the failure — previously a non-OK response was
            // silently ignored, so the user clicked "Finish" and nothing
            // happened (e.g. when the token was missing → 401).
            if (!dialogOpenRef.current) return false;
            toast({
                title: "Could not complete onboarding",
                description: "Please try again. If it persists, refresh and sign in.",
                variant: "destructive",
            });
            return false;
        } catch (err) {
            console.error("Failed to update onboarding status", err);
            if (!dialogOpenRef.current) return false;
            toast({
                title: "Error",
                description: "Something went wrong. Please try again.",
                variant: "error", // Use 'destructive' if 'error' variant doesn't exist in toast component, checking Toast.tsx showed default/success/error/warning
            });
            return false;
        } finally {
            completingBusyRef.current = false;
            setCompleting(false);
        }
    };

    const handleCreateSample = async () => {
        if (sampleCreateBusyRef.current || completingBusyRef.current) return;

        sampleCreateBusyRef.current = true;
        const requestId = sampleCreateRequestRef.current + 1;
        sampleCreateRequestRef.current = requestId;

        setSampleCreating(true);
        setSampleError(false);
        setSampleRunId(null);

        try {
            const runId = await createBrowserSample();
            if (
                sampleCreateRequestRef.current !== requestId ||
                !dialogOpenRef.current
            ) {
                return;
            }
            if (!runId) throw new Error("Missing run id");
            setSampleRunId(runId);
        } catch {
            if (
                sampleCreateRequestRef.current !== requestId ||
                !dialogOpenRef.current
            ) {
                return;
            }
            // Keep the copy generic: never expose a raw backend error or id.
            setSampleError(true);
        } finally {
            if (sampleCreateRequestRef.current === requestId) {
                sampleCreateBusyRef.current = false;
                setSampleCreating(false);
            }
        }
    };

    const handleOpenSampleAssignment = async () => {
        if (
            !sampleRunId ||
            sampleOpenBusyRef.current ||
            sampleCreateBusyRef.current ||
            completingBusyRef.current
        ) {
            return;
        }

        sampleOpenBusyRef.current = true;
        const requestId = sampleOpenRequestRef.current + 1;
        sampleOpenRequestRef.current = requestId;
        setSampleOpening(true);

        try {
            await completeOnboarding(sampleRunId);
        } finally {
            if (sampleOpenRequestRef.current === requestId) {
                sampleOpenBusyRef.current = false;
                setSampleOpening(false);
            }
        }
    };

    const starterModels = Array.from(new Set(providerCheck?.models ?? []));
    const showStarterCheck = Boolean(savedProvider && starterModels.length > 0);
    const starterCopy = starterCheckCopyForProvider(savedProvider?.id, starterResult);
    const nextStarterModel = savedProvider
        ? starterRecoveryModel(
              savedProvider.id,
              starterModel,
              providerCheck?.starterSuggestion,
              providerCheck?.starterAlternative,
              starterResult
          )
        : null;
    const showWrongAnswerRecovery =
        starterResult?.kind === "wrong_answer" && !nextStarterModel;
    const showLocalStarterRecovery =
        savedProvider?.id === "ollama" &&
        starterResult !== null &&
        starterResult.kind !== "passed" &&
        starterResult.kind !== "wrong_answer";
    const selectedProviderModel =
        providerOptions.find((provider) => provider.id === apiKeyProvider)
            ?.model ?? null;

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
                                            No key or model needed. On the next step you can also
                                            create the sample document in your browser. Or from
                                            your checkout, run{" "}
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
                                    {ollamaStatus === "available" && ollamaPlannerStatus === "cold" && (
                                        <div className="space-y-2">
                                            <p className="text-xs text-muted-foreground">
                                                For multi-step spreadsheets, you can load Qwen2.5 Coder 14B locally. This may take several minutes and use substantial memory. Ollama keeps it loaded for 10 minutes after use. This step sends no work data and leaves your model preferences unchanged.
                                            </p>
                                            <div className="flex flex-wrap items-center gap-2">
                                                <Button
                                                    type="button"
                                                    size="sm"
                                                    variant="outline"
                                                    onClick={prepareOllamaPlanner}
                                                    disabled={ollamaPlannerPreparing || ollamaConnecting}
                                                >
                                                    Prepare spreadsheet planner
                                                </Button>
                                                <Button
                                                    type="button"
                                                    size="sm"
                                                    variant="outline"
                                                    onClick={probeOllama}
                                                    disabled={ollamaPlannerPreparing || ollamaConnecting}
                                                >
                                                    Check again
                                                </Button>
                                            </div>
                                            {ollamaPlannerPreparing && (
                                                <p
                                                    className="text-xs text-muted-foreground"
                                                    role="status"
                                                >
                                                    Preparing the spreadsheet planner locally… This may take several minutes.
                                                </p>
                                            )}
                                            {ollamaPlannerError && (
                                                <div
                                                    className="space-y-2 rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-800 dark:border-red-900 dark:bg-red-950/30 dark:text-red-300"
                                                    role="alert"
                                                >
                                                    <p>{ollamaPlannerError}</p>
                                                    <div className="flex flex-wrap items-center gap-2">
                                                        <Button
                                                            type="button"
                                                            size="sm"
                                                            onClick={handleContinueWithSample}
                                                            disabled={ollamaPlannerPreparing || ollamaConnecting}
                                                        >
                                                            Continue without a model
                                                        </Button>
                                                        <a
                                                            href={`#${API_PROVIDER_SECTION_ID}`}
                                                            onClick={focusApiProviderSection}
                                                            className="inline-flex items-center text-purple-600 hover:underline dark:text-purple-400"
                                                        >
                                                            Use an approved API provider
                                                        </a>
                                                    </div>
                                                </div>
                                            )}
                                        </div>
                                    )}
                                    {ollamaStatus === "available" && ollamaPlannerStatus === "ready" && (
                                        <p className="text-xs text-muted-foreground">
                                            Qwen2.5 Coder 14B is loaded for spreadsheet planning. Try a sample and check which model answered.
                                        </p>
                                    )}
                                    {ollamaStatus === "available" && ollamaPlannerStatus === null && ollamaRuntimeStatus === "idle" && (
                                        <div className="space-y-2">
                                            <p className="text-xs text-muted-foreground">
                                                No chat model is loaded — the first reply can take longer.
                                            </p>
                                            <details className="text-xs text-muted-foreground">
                                                <summary className="cursor-pointer font-medium">
                                                    Prepare a local model
                                                </summary>
                                                <div className="mt-2 space-y-2">
                                                    <p>
                                                        On the Ollama host, use <code>ollama list</code> to see
                                                        installed models. Run an already installed approved model
                                                        in Ollama, then check <code>ollama ps</code> for its
                                                        context.
                                                    </p>
                                                    <Button
                                                        type="button"
                                                        size="sm"
                                                        variant="outline"
                                                        onClick={probeOllama}
                                                        disabled={ollamaConnecting}
                                                    >
                                                        Check again
                                                    </Button>
                                                </div>
                                            </details>
                                        </div>
                                    )}
                                    {ollamaStatus === "available" && ollamaPlannerStatus === null && ollamaRuntimeStatus === "running" && (
                                        <p className="text-xs text-muted-foreground">
                                            A chat model is loaded. Check a sample before starting real work.
                                        </p>
                                    )}
                                    {ollamaStatus === "empty" && (
                                        <div className="text-xs text-muted-foreground space-y-2">
                                            <p>
                                                Ollama is running, but no chat model was found. Embedding models cannot answer questions. Install a chat model and check again, or continue without a model.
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
                            <div
                                id={API_PROVIDER_SECTION_ID}
                                tabIndex={-1}
                                className="rounded-lg border border-gray-200 dark:border-gray-800 p-4 focus:outline-none"
                            >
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
                                    <div className="flex min-w-0 flex-col gap-1">
                                        <Label
                                            htmlFor="onboarding-api-provider"
                                            className="text-xs text-gray-600 dark:text-gray-300"
                                        >
                                            Provider
                                        </Label>
                                        <select
                                            id="onboarding-api-provider"
                                            aria-describedby={
                                                selectedProviderModel
                                                    ? "onboarding-configured-model"
                                                    : undefined
                                            }
                                            className="h-9 w-full min-w-0 rounded-md border border-gray-200 dark:border-gray-800 bg-transparent px-2 text-sm text-gray-900 dark:text-gray-100"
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
                                    </div>
                                    <div className="flex min-w-0 flex-col gap-1">
                                        <Label
                                            htmlFor="onboarding-api-key"
                                            className="text-xs text-gray-600 dark:text-gray-300"
                                        >
                                            API key
                                        </Label>
                                        <Input
                                            id="onboarding-api-key"
                                            type="password"
                                            placeholder={providerOptions.find(p => p.id === apiKeyProvider)?.placeholder || "API key"}
                                            value={apiKeyValue}
                                            onChange={(e) => setApiKeyValue(e.target.value)}
                                        />
                                    </div>
                                </div>
                                {selectedProviderModel && (
                                    <p
                                        id="onboarding-configured-model"
                                        data-testid="onboarding-configured-model"
                                        role="status"
                                        aria-live="polite"
                                        className="mt-2 min-w-0 break-words text-xs text-gray-600 dark:text-gray-300"
                                    >
                                        <span className="font-medium">
                                            Configured model:
                                        </span>{" "}
                                        <code className="rounded bg-gray-100 px-1 py-0.5 font-mono text-[11px] text-gray-900 break-all dark:bg-gray-800 dark:text-gray-100">
                                            {selectedProviderModel}
                                        </code>{" "}
                                        <span>
                                            Check availability after saving.
                                        </span>
                                    </p>
                                )}
                                <ProviderUsageNote providerId={apiKeyProvider} />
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
                                                {!starterModel && (
                                                    <option value="" disabled>
                                                        Choose a model to test
                                                    </option>
                                                )}
                                                {starterModels.map((modelId) => (
                                                    <option key={modelId} value={modelId}>
                                                        {modelId}
                                                    </option>
                                                ))}
                                            </select>
                                            {providerCheck?.starterSuggestion &&
                                                starterModel ===
                                                    providerCheck.starterSuggestion && (
                                                    <p className="text-xs text-gray-500 dark:text-gray-400">
                                                        {STARTER_SUGGESTION_GUIDANCE}
                                                    </p>
                                                )}
                                            {!starterModel &&
                                                providerCheck?.starterSelectionRequired &&
                                                !providerCheck.configuredModel && (
                                                    <p className="text-xs text-gray-500 dark:text-gray-400">
                                                        {
                                                            STARTER_SELECTION_REQUIRED_GUIDANCE
                                                        }
                                                    </p>
                                                )}
                                            {!starterModel &&
                                                providerCheck?.configuredModel &&
                                                !providerCheck.models.includes(
                                                    providerCheck.configuredModel
                                                ) && (
                                                    <p className="text-xs text-gray-500 dark:text-gray-400">
                                                        {
                                                            SAMPLE_MODEL_UNCONFIRMED_GUIDANCE
                                                        }
                                                    </p>
                                                )}
                                            <p className="text-xs text-muted-foreground">
                                                This sends one synthetic request to the
                                                selected provider, {savedProvider.label},
                                                and may incur provider usage. It needs no
                                                user data.
                                            </p>
                                            <ProviderUsageNote providerId={savedProvider.id} />
                                            <p className="text-xs text-muted-foreground">
                                                Testing another model here does not
                                                change your default.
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
                                                    {nextStarterModel && (
                                                        <div className="mt-2 space-y-2">
                                                            <p className="text-xs">
                                                                Another model from
                                                                the same provider,
                                                                ranked for planning.
                                                                Selecting it only
                                                                changes the model.
                                                                Click Run one sample
                                                                check to try it.
                                                            </p>
                                                            <Button
                                                                type="button"
                                                                size="sm"
                                                                variant="outline"
                                                                onClick={() =>
                                                                    handleStarterModelChange(
                                                                        nextStarterModel
                                                                    )
                                                                }
                                                            >
                                                                Select {nextStarterModel} for the next sample
                                                            </Button>
                                                        </div>
                                                    )}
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
                                            {starterResult?.kind === "passed" &&
                                              starterResult.provider &&
                                              starterResult.model && (
                                                <ModelTaskCheck
                                                  provider={starterResult.provider}
                                                  model={starterResult.model}
                                                />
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

                            <div className="rounded-lg border border-gray-200 dark:border-gray-800 p-4 text-left">
                                <p className="font-semibold text-sm">
                                    Create the sample document
                                </p>
                                <p className="mt-1 text-xs text-muted-foreground">
                                    Optional: saves fictional five-row CSV and assignment
                                    to this workspace. No model or send is needed. Expect
                                    the quote total to be USD 232,990.00.
                                </p>
                                <div
                                    className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center"
                                    aria-busy={sampleCreating || sampleOpening}
                                >
                                    <Button
                                        type="button"
                                        size="sm"
                                        onClick={handleCreateSample}
                                        disabled={sampleBusy || Boolean(sampleRunId)}
                                        aria-busy={sampleCreating}
                                    >
                                        {sampleCreating
                                            ? "Creating sample…"
                                            : "Create sample document"}
                                    </Button>
                                    {sampleRunId && (
                                        <Button
                                            type="button"
                                            size="sm"
                                            variant="outline"
                                            onClick={handleOpenSampleAssignment}
                                            disabled={sampleBusy}
                                            aria-busy={sampleOpening}
                                        >
                                            {sampleOpening
                                                ? "Opening…"
                                                : "Open sample assignment"}
                                        </Button>
                                    )}
                                </div>
                                {sampleError && (
                                    <div
                                        role="alert"
                                        className="mt-3 rounded-md border border-red-200 bg-red-50 p-3 text-left text-xs text-red-800 dark:border-red-900 dark:bg-red-950/30 dark:text-red-300"
                                    >
                                        <p>
                                            Could not create the sample. Check Assignments
                                            first in case it was saved, then try again.
                                        </p>
                                        <Button
                                            type="button"
                                            size="sm"
                                            onClick={handleCreateSample}
                                            disabled={sampleBusy}
                                            className="mt-2"
                                        >
                                            Retry
                                        </Button>
                                    </div>
                                )}
                                {sampleRunId && !sampleCreating && (
                                    <p
                                        role="status"
                                        aria-live="polite"
                                        className="mt-2 text-xs text-muted-foreground"
                                    >
                                        Open the assignment to check its status and
                                        review the document.
                                    </p>
                                )}
                            </div>

                            <p className="text-xs text-gray-500 dark:text-gray-400">
                                Prefer the terminal? Run{" "}
                                <code className="rounded bg-gray-100 px-1 py-0.5 font-mono text-[11px] dark:bg-gray-800">
                                    make sample
                                </code>{" "}
                                instead to create the same sample and employee training,
                                then open Assignments and check the same quote total. It
                                never sends anything.{" "}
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
                        disabled={activeStep === 0 || sampleBusy}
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
                        <Button
                            onClick={handleNext}
                            disabled={sampleBusy}
                            aria-busy={completing}
                            aria-label={
                                completing
                                    ? "Start Automating (finishing…)"
                                    : undefined
                            }
                        >
                            {activeStep === steps.length - 1
                                ? completing
                                    ? "Finishing…"
                                    : "Start Automating"
                                : "Next"}
                        </Button>
                    </div>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
};
