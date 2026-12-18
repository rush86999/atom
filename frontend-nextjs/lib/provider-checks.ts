type ProviderCheckKind =
    | "success"
    | "empty"
    | "unavailable"
    | "auth"
    | "quota"
    | "malformed"
    | "configured_unavailable"
    | "no_sample_target";

export interface ProviderCheckState {
    kind: ProviderCheckKind;
    models: string[];
    modelCount: number | null;
    configuredModel: string | null;
    starterSuggestion?: string | null;
    starterAlternative?: string | null;
    starterSelectionRequired?: boolean;
}

export const SAMPLE_MODEL_UNCONFIRMED_GUIDANCE =
    "Choose a model for this sample. The provider did not confirm your configured model for this text sample.";

export const STARTER_SUGGESTION_GUIDANCE =
    "Suggested for planning based on model scores. Run the sample, then review a practice task before using real data.";

export const STARTER_SELECTION_REQUIRED_GUIDANCE =
    "No model is recommended for this provider. Choose a model manually, then run the sample.";

export function initialSampleModel(check: ProviderCheckState): string {
    if (check.kind !== "success") {
        return "";
    }

    if (check.configuredModel) {
        return check.models.includes(check.configuredModel)
            ? check.configuredModel
            : "";
    }

    if (check.starterSelectionRequired) {
        return "";
    }

    if (check.starterSuggestion) {
        return check.starterSuggestion;
    }

    return check.models.length > 0 ? check.models[0] : "";
}

export const PROVIDER_CHECK_COPY: Record<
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
    no_sample_target: {
        title: "No model available for the sample",
        description:
            "Choose a specific model in Settings → AI: a chat model that supports structured text. Then check again, or continue without one. Embedding and other non-chat models cannot run the text sample.",
        className:
            "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200",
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
// {success, data: {ok, status, message, model?, model_count?, configured_model_available?, configured_model_sample_eligible?, sample_models?, starter_bundled_model?}}.
// model_count, configured_model_available, and configured_model_sample_eligible
// are optional on older APIs. When configured_model_sample_eligible is false,
// the configured model is present but cannot run text samples (for example an
// embedding model), so it must never be offered as a sample option.
// Only a nonempty sample_models catalogue confirms that models are available;
// it never proves that the configured model itself can run.
// starter_bundled_model === true means model is auto-installed rather than
// configured. For starter sample selection it is treated as no configured
// model and the bundled model's availability flags are ignored. Any other
// value keeps the conservative configured-model behavior.
const readModelMetadata = (data: any) => {
    const rawCount = data?.model_count;
    const modelCount =
        typeof rawCount === "number" && Number.isFinite(rawCount) && rawCount >= 0
            ? Math.floor(rawCount)
            : null;
    const starterBundledModel = data?.starter_bundled_model === true;
    const configuredModel =
        !starterBundledModel &&
        typeof data?.model === "string" &&
        data.model.trim().length > 0
            ? data.model.trim()
            : null;
    const configuredModelAvailable =
        !starterBundledModel &&
        typeof data?.configured_model_available === "boolean"
            ? data.configured_model_available
            : null;
    const configuredModelSampleEligible =
        !starterBundledModel &&
        typeof data?.configured_model_sample_eligible === "boolean"
            ? data.configured_model_sample_eligible
            : null;
    return {
        modelCount,
        configuredModel,
        configuredModelAvailable,
        configuredModelSampleEligible,
    };
};

export const parseProviderCheckResponse = (
    httpOk: boolean,
    httpStatus: number,
    body: any,
    expectedProvider: string
): ProviderCheckState => {
    const envelope = body && typeof body === "object" ? body : null;
    const data =
        envelope?.data && typeof envelope.data === "object" && !Array.isArray(envelope.data)
            ? envelope.data
            : null;
    const {
        modelCount,
        configuredModel,
        configuredModelAvailable,
        configuredModelSampleEligible,
    } = readModelMetadata(data);
    const rawStarterSuggestion = data?.starter_suggestion;
    const rawStarterAlternative = data?.starter_alternative;
    const starterSelectionRequired = data?.starter_selection_required === true;
    const starterSuggestion =
        typeof rawStarterSuggestion === "string" &&
        rawStarterSuggestion.trim().length > 0
            ? rawStarterSuggestion.trim()
            : null;
    const starterAlternative =
        typeof rawStarterAlternative === "string" &&
        rawStarterAlternative.trim().length > 0 &&
        rawStarterAlternative.trim() !== starterSuggestion
            ? rawStarterAlternative.trim()
            : null;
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

    if (
        Object.prototype.hasOwnProperty.call(data, "provider") &&
        data.provider !== expectedProvider
    ) {
        return { kind: "malformed", models: [], modelCount: null, configuredModel: null };
    }

    const catalogue = data.sample_models;
    const configuredModelIneligible = configuredModelSampleEligible === false;
    const sampleModels = Array.isArray(catalogue)
        ? (catalogue as unknown[])
              .filter((model): model is string => typeof model === "string")
              .map((model) => model.trim())
              .filter((model) => model.length > 0)
        : [];
    // An ineligible configured model stays visible via configuredModel for
    // context, but it is never a selectable sample target, even when the
    // provider's sample catalogue happens to include it.
    const models =
        configuredModelIneligible && configuredModel
            ? sampleModels.filter((model) => model !== configuredModel)
            : sampleModels;
    const metadata = { modelCount, configuredModel };

    // The backend explicitly says the configured model is not in the catalogue.
    if (configuredModelAvailable === false) {
        return { kind: "configured_unavailable", models, ...metadata };
    }

    // A confirmed configured model is a vetted selector option even when the
    // short catalogue sample omits it. Unknown or ineligible availability
    // never adds it.
    const vettedModels =
        configuredModelAvailable === true &&
        !configuredModelIneligible &&
        configuredModel &&
        !models.includes(configuredModel)
            ? [...models, configuredModel]
            : models;

    if (catalogue !== undefined && catalogue !== null) {
        if (!Array.isArray(catalogue)) {
            return { kind: "malformed", models: [], ...metadata };
        }
        if (!catalogue.every((model: unknown) => typeof model === "string")) {
            return { kind: "malformed", models: [], ...metadata };
        }
    }

    // The configured model exists but cannot run the text sample. If it was
    // the only candidate, there is no eligible sample target to offer.
    if (configuredModelIneligible && vettedModels.length === 0) {
        return { kind: "no_sample_target", models: [], ...metadata };
    }

    const selectionMetadata = starterSelectionRequired
        ? { starterSelectionRequired: true }
        : {};

    if (catalogue === undefined || catalogue === null) {
        // Older APIs may omit sample_models; a positive model_count still
        // confirms catalogue availability without proving the configured model.
        if (vettedModels.length > 0 || (modelCount !== null && modelCount > 0)) {
            return {
                kind: "success",
                models: vettedModels,
                ...metadata,
                ...selectionMetadata,
            };
        }
        return { kind: "empty", models: [], ...metadata };
    }

    if (
        vettedModels.length === 0 &&
        catalogue.length === 0 &&
        modelCount !== null &&
        modelCount > 0
    ) {
        return { kind: "no_sample_target", models: [], ...metadata };
    }

    if (vettedModels.length === 0) return { kind: "empty", models: [], ...metadata };
    // A backend starter suggestion is honored only when no model is configured
    // and the backend does not require a manual selection.
    // Configured and ineligible configured models keep their existing precedence.
    if (starterSuggestion && !configuredModel && !starterSelectionRequired) {
        const suggestionModels = vettedModels.includes(starterSuggestion)
            ? vettedModels
            : [...vettedModels, starterSuggestion];
        if (starterAlternative) {
            return {
                kind: "success",
                models: suggestionModels.includes(starterAlternative)
                    ? suggestionModels
                    : [...suggestionModels, starterAlternative],
                ...metadata,
                ...selectionMetadata,
                starterSuggestion,
                starterAlternative,
            };
        }
        return {
            kind: "success",
            models: suggestionModels,
            ...metadata,
            ...selectionMetadata,
            starterSuggestion,
        };
    }
    return {
        kind: "success",
        models: vettedModels,
        ...metadata,
        ...selectionMetadata,
    };
};

type StarterCheckKind =
    | "passed"
    | "wrong_answer"
    | "route_mismatch"
    | "unavailable"
    | "refused"
    | "timeout"
    | "malformed"
    | "not_eligible";

export interface StarterCheckResult {
    kind: StarterCheckKind;
    provider: string | null;
    model: string | null;
}

export const STARTER_CHECK_COPY: Record<
    StarterCheckKind,
    { title: string; description: string; className: string }
> = {
    passed: {
        title: "Sample passed",
        description:
            "One synthetic sample passed. This does not qualify a task or verify other settings. Before connecting business apps, try a fictional task with a known answer, correct one fact, then try a new request with a key detail missing. Expect the model to ask rather than guess. Before sending a draft, review each fact against its source.",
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
            "The selected model was unavailable for this request. Check that its runtime is running and that you can access the model, then retry or choose another model.",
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
            "The model did not answer in time. If your local model is still loading, wait until it is ready and the earlier request has finished before retrying. If the timeout persists, choose a different model or use the sample document.",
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
    not_eligible: {
        title: "Selected model is not eligible",
        description:
            "This model does not meet the requirements for the sample, so no request was sent to it. Choose a different model, then run the sample again.",
        className:
            "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200",
    },
};

export function starterCheckCopyForProvider(
    providerId: string | null | undefined,
    result: StarterCheckResult | null | undefined
): (typeof STARTER_CHECK_COPY)[StarterCheckKind] | null {
    if (!result) {
        return null;
    }
    const copy = STARTER_CHECK_COPY[result.kind];
    if (providerId?.trim().toLowerCase() !== "ollama" || result.kind !== "timeout") {
        return copy;
    }
    return {
        ...copy,
        description:
            "Verify with ollama ps that the selected model is loaded, wait for the earlier request to finish, then retry manually or choose a smaller installed model.",
    };
}

const STARTER_FAILURE_STATUS: Record<string, StarterCheckKind> = {
    wrong_answer: "wrong_answer",
    route_mismatch: "route_mismatch",
    unavailable: "unavailable",
    refused: "refused",
    timeout: "timeout",
    // A successful wire response whose structured sample was unusable.
    malformed_response: "malformed",
    malformed: "malformed",
    // Refused before inference because the selected pin is not eligible.
    not_eligible: "not_eligible",
};

// POST /api/ai/providers/{id}/starter-check returns
// {success, data: {status, passed, provider, model}, message}.
// A pass is shown only when the complete envelope is positive and the
// returned provider/model exactly match what was requested. Backend message
// text is never surfaced; failures map to fixed, actionable recovery copy.
export const parseStarterCheckResponse = (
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

export function starterRecoveryModel(
    provider: string,
    selectedModel: string,
    suggestion: string | null | undefined,
    alternative: string | null | undefined,
    result: StarterCheckResult | null | undefined
): string | null {
    if (!result || result.kind !== "wrong_answer") {
        return null;
    }
    if (result.provider !== provider || result.model !== selectedModel) {
        return null;
    }
    const normalizedSuggestion =
        typeof suggestion === "string" ? suggestion.trim() : "";
    const normalizedAlternative =
        typeof alternative === "string" ? alternative.trim() : "";
    if (
        normalizedSuggestion.length === 0 ||
        selectedModel !== normalizedSuggestion ||
        normalizedAlternative.length === 0 ||
        normalizedAlternative === normalizedSuggestion
    ) {
        return null;
    }
    return normalizedAlternative;
}

export function providerUsageNote(providerId: string): string | null {
  switch (providerId) {
    case "opencode-go":
      return "OpenCode Go is designed for coding agents. Check your plan before using it for business tasks.";
    case "opencode":
      return "This route uses OpenCode Zen by default. Usage may be billed separately from Go.";
    default:
      return null;
  }
}
