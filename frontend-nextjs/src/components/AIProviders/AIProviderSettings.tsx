import { ProviderUsageNote } from "@/components/Onboarding/ProviderUsageNote";
import React, { useState, useEffect, useCallback, useRef } from "react";
import { useToast } from "@/components/ui/use-toast";
import { authHeaders } from "@/lib/auth-headers";
import {
  initialSampleModel,
  SAMPLE_MODEL_UNCONFIRMED_GUIDANCE,
  STARTER_SELECTION_REQUIRED_GUIDANCE,
  STARTER_SUGGESTION_GUIDANCE,
  parseProviderCheckResponse,
  parseStarterCheckResponse,
  starterCheckCopyForProvider,
  starterRecoveryModel,
  type StarterCheckResult,
} from "@/lib/provider-checks";
import { ModelTaskCheck } from "@/components/Onboarding/ModelTaskCheck";


// Types shared across both frontends
export interface AIProvider {
  name: string;
  description: string;
  acquisition_url: string;
  expected_format: string;
  capabilities: string[];
  models: string[];
}

export interface AIProviderStatus {
  configured: boolean;
  test_result: {
    success: boolean;
    message: string;
  };
  check?: {
    success: boolean;
    message: string;
    status: string;
    at: string;
    model?: string | null;
    configured_model_available?: boolean | null;
  } | null;
  // The model currently configured for this provider, as reported by the
  // providers endpoint (p.provider.model). Historical check data is only
  // actionable when it refers to this same model.
  configured_model?: string | null;
  provider_info: AIProvider;
}

const isConfiguredModelUnavailable = (status: AIProviderStatus): boolean => {
  const check = status.check;
  const checkedModel =
    typeof check?.model === "string" ? check.model.trim() : "";
  const configuredModel =
    typeof status.configured_model === "string"
      ? status.configured_model.trim()
      : "";
  return status.configured
    && check?.success === true
    && check.configured_model_available === false
    && checkedModel.length > 0
    && configuredModel.length > 0
    && checkedModel === configuredModel;
};

export interface UserAPIKeyStatus {
  user_id: string;
  status: Record<string, AIProviderStatus>;
  summary: {
    total_available: number;
    total_configured: number;
    total_working: number;
  };
}

export interface ProviderPolicy {
  mode: "unset" | "automatic" | "selected" | "invalid";
  allowed_providers: string[];
  allowed_routes?: { provider: string; model: string }[] | null;
  preferred: { provider: string; model: string } | null;
  source: "env" | "db" | "default" | "invalid";
  managed_by_env: boolean;
  revision: string;
  error: string | null;
  scope: string;
}

export interface AIProviderSettingsProps {
  userId?: string;
  baseApiUrl?: string;
  className?: string;
}

interface SampleModelOffer {
  models: string[];
  selectedModel: string;
  configuredModel: string | null;
  starterSuggestion: string | null;
  starterAlternative: string | null;
  starterSelectionRequired: boolean;
}

const AIProviderSettings: React.FC<AIProviderSettingsProps> = ({
  userId = "current-user",
  baseApiUrl = "/api",
  className = "",
}) => {
  const { toast } = useToast();
  const [userStatus, setUserStatus] = useState<UserAPIKeyStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [testing, setTesting] = useState<string | null>(null);
  const [saving, setSaving] = useState<string | null>(null);
  const [sampleOffers, setSampleOffers] = useState<Record<string, SampleModelOffer>>({});
  const [sampleResults, setSampleResults] = useState<Record<string, StarterCheckResult>>({});
  const [sampleErrors, setSampleErrors] = useState<Record<string, string>>({});
  const [sampleRunning, setSampleRunning] = useState<string | null>(null);
  const sampleInFlight = useRef<Set<string>>(new Set());
  const sampleEpoch = useRef<Record<string, number>>({});
  const activeUserId = useRef(userId);
  const [apiKeys, setApiKeys] = useState<Record<string, string>>({});
  const [showKeyInput, setShowKeyInput] = useState<Record<string, boolean>>({});
  const [policy, setPolicy] = useState<ProviderPolicy | null>(null);
  const [policyMode, setPolicyMode] = useState<"automatic" | "selected">("automatic");
  const [policyAllowed, setPolicyAllowed] = useState<string[]>([]);
  const [policyPreferred, setPolicyPreferred] = useState("");
  const [policyPreferredModel, setPolicyPreferredModel] = useState("");
  const [policyOnlyModel, setPolicyOnlyModel] = useState(false);
  const [policyLockedRoutes, setPolicyLockedRoutes] = useState<
    { provider: string; model: string }[] | null
  >(null);
  const [policySaving, setPolicySaving] = useState(false);
  const [policyError, setPolicyError] = useState<string | null>(null);
  const [providerFilter, setProviderFilter] = useState("");
  const providerFilterInputRef = useRef<HTMLInputElement>(null);

  const bumpSampleEpoch = (provider: string) => {
    const next = (sampleEpoch.current[provider] || 0) + 1;
    sampleEpoch.current[provider] = next;
    return next;
  };

  const invalidateSampleRequest = (provider: string) => {
    const epoch = bumpSampleEpoch(provider);
    sampleInFlight.current.delete(provider);
    setSampleRunning((prev) => (prev === provider ? null : prev));
    return epoch;
  };

  const clearSampleResult = (provider: string) => {
    setSampleResults((prev) => {
      if (!(provider in prev)) return prev;
      const next = { ...prev };
      delete next[provider];
      return next;
    });
    setSampleErrors((prev) => {
      if (!(provider in prev)) return prev;
      const next = { ...prev };
      delete next[provider];
      return next;
    });
  };

  const clearSampleOffer = (provider: string) => {
    setSampleOffers((prev) => {
      if (!(provider in prev)) return prev;
      const next = { ...prev };
      delete next[provider];
      return next;
    });
    clearSampleResult(provider);
  };

  // Satellite Key State
  const [satelliteKey, setSatelliteKey] = useState<string | null>(null);
  const [showSatelliteKey, setShowSatelliteKey] = useState(false);
  const [rotatingKey, setRotatingKey] = useState(false);

  // Satellite Setup State
  const [installStatus, setInstallStatus] = useState<'idle' | 'installing' | 'success' | 'error'>('idle');
  const [installLogs, setInstallLogs] = useState("");

  const handleInitializeBrowser = async () => {
    // Check if we are in Tauri
    const isTauri = typeof window !== 'undefined' && (window as any).__TAURI__ !== undefined;

    if (!isTauri) {
      alert("Browser automation initialization is only available in the Desktop App.");
      return;
    }

    try {
      setInstallStatus('installing');
      setInstallLogs("Starting initialization...\n> Checking Python 3\n> Creating virtual environment\n> Installing playwright & websockets\n> Downloading Chromium...");

      const { invoke } = await import('@tauri-apps/api/core');
      const res = await invoke('install_satellite_dependencies') as any;

      if (res.success) {
        setInstallStatus('success');
        setInstallLogs(prev => prev + "\n\n✅ " + res.message);
      } else {
        setInstallStatus('error');
        setInstallLogs(prev => prev + "\n\n❌ Error: " + res.error + (res.details ? "\n" + res.details : ""));
      }
    } catch (err) {
      setInstallStatus('error');
      setInstallLogs(prev => prev + "\n\n❌ Exception: " + String(err));
    }
  };

  const loadSatelliteKey = useCallback(async () => {
    try {
      const response = await fetch(`${baseApiUrl}/satellite/key`);
      if (response.ok) {
        const data = await response.json();
        setSatelliteKey(data.api_key);
      }
    } catch (err) {
      console.error("Failed to load satellite key:", err);
    }
  }, [baseApiUrl]);

  const rotateSatelliteKey = async () => {
    if (!window.confirm("Are you sure you want to rotate your Satellite Key? Existing local connections will be disconnected.")) {
      return;
    }

    try {
      setRotatingKey(true);
      const response = await fetch(`${baseApiUrl}/satellite/rotate`, { method: "POST" });
      if (response.ok) {
        const data = await response.json();
        setSatelliteKey(data.api_key);
      } else {
        alert("Failed to rotate key");
      }
    } catch (err) {
      alert("Error rotating key");
    } finally {
      setRotatingKey(false);
    }
  };

  const loadUserAPIKeyStatus = useCallback(async () => {
    try {
      setLoading(true);
      // Use the correct BYOK endpoint. GET /api/ai/providers is auth-gated
      // (byok_routes.get_ai_providers) — round 80 documented this exact bug
      // class: raw fetch() callers dropping the Authorization header.
      const response = await fetch(`${baseApiUrl}/ai/providers`, {
        headers: authHeaders(),
      });
      if (!response.ok) {
        throw new Error("Failed to load AI providers");
      }
      const data = await response.json();

      // The endpoint wraps its payload in the standard ApiResponse envelope
      // ({success, data: {providers, ...}}); older callers read top-level
      // `providers`, which is undefined → an empty/erroring page. Accept both.
      const payload = data?.data?.providers ? data.data : data;

      // Transform backend response to expected state format
      // Backend returns { providers: [{provider: {...}, usage: {...}, has_api_keys: bool, status: str}], ... }
      if (payload.providers) {
        const statusMap: Record<string, AIProviderStatus> = {};
        let configuredCount = 0;
        let workingCount = 0;

        payload.providers.forEach((p: any) => {
          const configuredModel =
            typeof p.provider.model === "string" && p.provider.model.trim()
              ? p.provider.model.trim()
              : null;
          const check = p.has_api_keys && p.usage?.last_check_at
            ? {
                success: p.usage.last_check_ok === true,
                message: p.usage.last_check_message || "",
                status: p.usage.last_check_status || "unavailable",
                at: p.usage.last_check_at,
                model: typeof p.usage.last_check_model === "string"
                  ? p.usage.last_check_model
                  : null,
                configured_model_available:
                  p.usage.last_check_configured_model_available === true
                  || p.usage.last_check_configured_model_available === false
                    ? p.usage.last_check_configured_model_available
                    : null,
              }
            : null;
          statusMap[p.provider.id] = {
            configured: p.has_api_keys,
            // "active" means a key exists and the provider is enabled. It
            // is NOT a successful connection check. Only last_check_* from
            // an explicit Test action may say Ready/Authentication/Quota.
            test_result: {
              success: check?.success === true,
              message: check
                ? check.message
                : p.has_api_keys
                  ? "Key saved — not checked"
                  : "Not configured",
            },
            check,
            configured_model: configuredModel,
            provider_info: {
              name: p.provider.name,
              description: p.provider.description,
              acquisition_url: p.provider.base_url || "", // Backend might not have this, default to empty
              expected_format: "Provider-specific key",
              capabilities: p.provider.supported_tasks,
              models: [configuredModel || "default"]
            }
          };
          if (p.has_api_keys) configuredCount++;
          if (check?.success === true) workingCount++;
        });

        setUserStatus({
          user_id: userId,
          status: statusMap,
          summary: {
            total_available: payload.total_providers,
            total_configured: configuredCount,
            total_working: workingCount
          }
        });
      } else {
        setError("Invalid response format from server");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "An error occurred");
    } finally {
      setLoading(false);
    }
  }, [baseApiUrl, userId]);

  const applyPolicy = useCallback((next: ProviderPolicy | null) => {
    setPolicy(next);
    if (!next) return;
    setPolicyMode(next.mode === "selected" ? "selected" : "automatic");
    setPolicyAllowed(next.allowed_providers || []);
    setPolicyPreferred(next.preferred?.provider || "");
    setPolicyPreferredModel(next.preferred?.model || "");
    const routes = Array.isArray(next.allowed_routes)
      ? next.allowed_routes
      : null;
    const preferred = next.preferred;
    const matchesPreferred = routes !== null
      && routes.length === 1
      && preferred != null
      && routes[0]?.provider === preferred.provider
      && routes[0]?.model === preferred.model;
    setPolicyOnlyModel(matchesPreferred);
    setPolicyLockedRoutes(
      routes !== null && !matchesPreferred ? routes : null);
  }, []);

  const loadProviderPolicy = useCallback(async () => {
    try {
      const response = await fetch(`${baseApiUrl}/ai/provider-policy`, {
        headers: authHeaders(),
      });
      if (response.status === 404) {
        // Older backend: keep the provider list usable, but say so.
        setPolicy(null);
        setPolicyError(
          "Provider routing policy is not available on this backend build.");
        return;
      }
      if (!response.ok) {
        throw new Error(`Failed to load provider policy (${response.status})`);
      }
      const body = await response.json();
      const next = body?.data?.policy ?? body?.policy ?? null;
      applyPolicy(next);
      setPolicyError(next?.error || null);
    } catch (err) {
      setPolicyError(
        err instanceof Error ? err.message : "Failed to load provider policy");
    }
  }, [baseApiUrl, applyPolicy]);

  const saveProviderPolicy = async () => {
    const preferred = policyPreferred && policyPreferredModel
      ? { provider: policyPreferred, model: policyPreferredModel }
      : null;
    if (policyOnlyModel && (policyMode !== "selected" || !preferred)) {
      setPolicyError(
        'Uncheck "Use only this model" first before saving. It requires '
        + "selected mode with a preferred provider and model.");
      return;
    }
    try {
      setPolicySaving(true);
      setPolicyError(null);
      const allowed = policyMode === "selected" ? policyAllowed : [];
      if (preferred && policyMode === "selected"
          && !allowed.includes(preferred.provider)) {
        throw new Error(
          "Preferred provider must also be selected in the allowed set.");
      }
      const requestBody: {
        mode: "automatic" | "selected";
        allowed_providers: string[];
        preferred: { provider: string; model: string } | null;
        allowed_routes?: { provider: string; model: string }[];
      } = {
        mode: policyMode,
        allowed_providers: allowed,
        preferred,
      };
      if (policyLockedRoutes !== null) {
        requestBody.allowed_routes = policyLockedRoutes;
      } else if (policyOnlyModel && preferred) {
        requestBody.allowed_routes = [preferred];
      }
      const response = await fetch(`${baseApiUrl}/ai/provider-policy`, {
        method: "PUT",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(requestBody),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(
          body?.detail || body?.message
          || `Provider policy was rejected (${response.status})`);
      }
      const next = body?.data?.policy ?? body?.policy ?? null;
      applyPolicy(next);
      toast({
        title: "Routing policy saved",
        description: next?.mode === "selected"
          ? "Only the selected providers may receive requests."
          : "Any enabled provider may receive requests.",
      });
    } catch (err) {
      // The prior effective policy remains in force on failed saves; put
      // the controls back to it instead of leaving the rejected draft
      // looking effective.
      applyPolicy(policy);
      setPolicyError(
        err instanceof Error ? err.message : "Failed to save provider policy");
    } finally {
      setPolicySaving(false);
    }
  };

  useEffect(() => {
    activeUserId.current = userId;
    Object.keys(sampleEpoch.current).forEach((provider) => {
      sampleEpoch.current[provider] += 1;
    });
    sampleInFlight.current.clear();
    setSampleOffers({});
    setSampleResults({});
    setSampleErrors({});
    setSampleRunning(null);
    setTesting(null);
  }, [userId]);

  useEffect(() => {
    loadUserAPIKeyStatus();
    loadProviderPolicy();
    loadSatelliteKey();
  }, [userId, baseApiUrl, loadSatelliteKey, loadUserAPIKeyStatus,
      loadProviderPolicy]);

  const saveAPIKey = async (provider: string, apiKey: string) => {
    try {
      setSaving(provider);
      // BUG-105: Previously fired a duplicate body-less POST first (dead code
      // left over from an exploration). Now sends a single POST with the key
      // in the body (BUG-069 fix).
      const saveResponse = await fetch(
        `${baseApiUrl}/ai/providers/${provider}/keys?key_name=default`,
        {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ api_key: apiKey }),
        }
      );

      if (!saveResponse.ok) {
        throw new Error("Failed to save API key");
      }

      const data = await saveResponse.json();
      if (data.success) {
        setApiKeys((prev) => ({ ...prev, [provider]: "" }));
        setShowKeyInput((prev) => ({ ...prev, [provider]: false }));
        invalidateSampleRequest(provider);
        clearSampleOffer(provider);
        await loadUserAPIKeyStatus();
      } else {
        setError(data.message || "Failed to save API key");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "An error occurred");
    } finally {
      setSaving(null);
    }
  };

  const deleteAPIKey = async (provider: string) => {
    try {
      const response = await fetch(
        `${baseApiUrl}/ai/providers/${provider}/keys/default`,
        {
          method: "DELETE",
          headers: authHeaders(),
        },
      );

      if (!response.ok) {
        throw new Error("Failed to delete API key");
      }

      const data = await response.json();
      if (data.success) {
        invalidateSampleRequest(provider);
        clearSampleOffer(provider);
        await loadUserAPIKeyStatus();
      } else {
        setError("Failed to delete API key");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "An error occurred");
    }
  };

  const testAPIKey = async (provider: string) => {
    if (testing === provider) return;
    const requestUserId = activeUserId.current;
    const requestEpoch = invalidateSampleRequest(provider);
    clearSampleOffer(provider);
    const isStale = () =>
      activeUserId.current !== requestUserId
      || (sampleEpoch.current[provider] || 0) !== requestEpoch;

    try {
      setTesting(provider);
      // BUG-104: Previously just re-read cached status — never actually tested
      // the key against the provider. Now calls the backend test endpoint.
      const testResponse = await fetch(
        `${baseApiUrl}/ai/providers/${provider}/test`,
        { method: "POST", headers: authHeaders() }
      );
      let testData: any = null;
      try {
        testData = await testResponse.json();
      } catch {
        testData = null;
      }
      if (isStale()) return;

      const parsed = parseProviderCheckResponse(
        testResponse.ok, testResponse.status, testData, provider);
      const data = testData?.data;
      const strictSuccess = testResponse.ok
        && testData?.success === true
        && data?.ok === true
        && data?.provider === provider
        && (parsed.kind === "success"
          || parsed.kind === "no_sample_target"
          || parsed.kind === "configured_unavailable");
      const detailMessage =
        testData?.message || data?.message
        || testData?.error || testData?.detail;

      if (strictSuccess) {
        const configuredUnavailable =
          parsed.kind === "configured_unavailable";
        const models = Array.from(new Set(
          (parsed.models || [])
            .filter((model): model is string =>
              typeof model === "string" && model.trim().length > 0)
            .map((model) => model.trim())
        ));
        if (models.length > 0) {
          // A configured model that was not confirmed must not silently fall
          // through to an alternative. Keep valid alternatives available for
          // an explicit manual sample check, but start unselected.
          const selectedModel = initialSampleModel(parsed);
          setSampleOffers((prev) => ({
            ...prev,
            [provider]: {
              models,
              selectedModel,
              configuredModel: parsed.configuredModel,
              starterSuggestion: parsed.starterSuggestion ?? null,
              starterAlternative: parsed.starterAlternative ?? null,
              starterSelectionRequired:
                parsed.starterSelectionRequired === true,
            },
          }));
          clearSampleResult(provider);
        }
        const checkedAt = data?.checked_at
          ? new Date(data.checked_at).toLocaleString()
          : "just now";
        toast({
          title: "Connection checked",
          description: parsed.kind === "no_sample_target"
            ? "Provider connected. Choose a chat model that supports structured text and check again before running the sample."
            : configuredUnavailable
              ? `Configured model unavailable for ${provider}. Update the model or provider, then recheck. Testing another model does not change your default.`
              : `${provider} answered a bounded models-list check at ${checkedAt}.`,
        });
      } else {
        toast({
          title: "Connection check failed",
          description: detailMessage || "The provider did not answer the check.",
          variant: "error",
        });
      }
      await loadUserAPIKeyStatus();
    } catch {
      if (!isStale()) {
        toast({
          title: "Connection Failed",
          description: "Network error during test.",
          variant: "error",
        });
      }
    } finally {
      setTesting((prev) => (prev === provider ? null : prev));
    }
  };

  const handleSampleModelChange = (provider: string, model: string) => {
    invalidateSampleRequest(provider);
    clearSampleResult(provider);
    setSampleOffers((prev) => {
      const offer = prev[provider];
      if (!offer) return prev;
      return {
        ...prev,
        [provider]: { ...offer, selectedModel: model },
      };
    });
  };

  const runSampleCheck = async (
    provider: string,
    offer: SampleModelOffer,
  ) => {
    const model = offer.selectedModel;
    if (!model || sampleInFlight.current.size > 0) return;

    const requestUserId = activeUserId.current;
    const requestEpoch = bumpSampleEpoch(provider);
    sampleInFlight.current.add(provider);
    setSampleRunning(provider);
    clearSampleResult(provider);

    try {
      const response = await fetch(
        `${baseApiUrl}/ai/providers/${provider}/starter-check`,
        {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ model_id: model, confirm: true }),
        }
      );
      let body: any = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      if (
        activeUserId.current !== requestUserId
        || (sampleEpoch.current[provider] || 0) !== requestEpoch
      ) return;

      const result = parseStarterCheckResponse(
        response.ok, provider, model, body);
      setSampleResults((prev) => ({ ...prev, [provider]: result }));
    } catch {
      if (
        activeUserId.current === requestUserId
        && (sampleEpoch.current[provider] || 0) === requestEpoch
      ) {
        setSampleErrors((prev) => ({
          ...prev,
          [provider]: "Sample check could not be completed.",
        }));
      }
    } finally {
      if (
        activeUserId.current === requestUserId
        && (sampleEpoch.current[provider] || 0) === requestEpoch
      ) {
        sampleInFlight.current.delete(provider);
        setSampleRunning((prev) => (prev === provider ? null : prev));
      }
    }
  };

  const toggleKeyInput = (provider: string) => {
    const willOpen = !showKeyInput[provider];
    if (willOpen) {
      invalidateSampleRequest(provider);
      clearSampleOffer(provider);
    }
    setShowKeyInput((prev) => ({
      ...prev,
      [provider]: !prev[provider],
    }));
  };

  const handleKeyChange = (provider: string, value: string) => {
    invalidateSampleRequest(provider);
    clearSampleOffer(provider);
    setApiKeys((prev) => ({
      ...prev,
      [provider]: value,
    }));
  };

  if (loading) {
    return (
      <div className={`ai-provider-settings ${className}`}>
        <div className="loading">Loading AI provider status...</div>
      </div>
    );
  }

  const getProviderCategory = (capabilities: string[] = []) => {
    if (capabilities.includes("reasoning")) return "Core Intelligence";
    if (capabilities.includes("vision") || capabilities.includes("pdf_ocr")) return "Vision & Extraction";
    return "Specialized & Alternatives";
  };

  // Provider names are not guaranteed to be unique across catalogue IDs.
  // Only collide-prone names get the actual provider ID added, so existing
  // unique names remain unchanged everywhere.
  const providerEntries = Object.entries(userStatus?.status || {});
  const providerNameCounts = new Map<string, number>();
  providerEntries.forEach(([, providerStatus]) => {
    const nameKey = (providerStatus.provider_info.name || "")
      .trim()
      .toLocaleLowerCase();
    if (!nameKey) return;
    providerNameCounts.set(nameKey, (providerNameCounts.get(nameKey) || 0) + 1);
  });
  const providerDisplayName = (
    providerId: string,
    providerStatus: AIProviderStatus,
  ) => {
    const rawName = (providerStatus.provider_info.name || "").trim()
      || providerId;
    const nameKey = rawName.toLocaleLowerCase();
    return (providerNameCounts.get(nameKey) || 0) > 1
      ? `${rawName} (${providerId})`
      : rawName;
  };

  // The filter is purely a view over category cards. It intentionally
  // searches only provider names, IDs, and models — never credentials.
  const providerFilterQuery = providerFilter.trim().toLocaleLowerCase();
  const filteredProviderEntries = providerFilterQuery
    ? providerEntries.filter(([providerId, providerStatus]) => {
        const name = providerDisplayName(providerId, providerStatus)
          .toLocaleLowerCase();
        const id = providerId.toLocaleLowerCase();
        const models = (providerStatus.provider_info.models || [])
          .map((model) => String(model).toLocaleLowerCase());
        return name.includes(providerFilterQuery)
          || id.includes(providerFilterQuery)
          || models.some((model) => model.includes(providerFilterQuery));
      })
    : providerEntries;
  const filteredProviderCount = filteredProviderEntries.length;
  const totalProviderCount = providerEntries.length;
  const noProvidersMatch = providerFilterQuery.length > 0
    && filteredProviderCount === 0;
  const clearProviderFilter = () => {
    setProviderFilter("");
    providerFilterInputRef.current?.focus();
  };

  if (error) {
    return (
      <div className={`ai-provider-settings ${className}`}>
        <div className="error-message">
          {error}
          <button onClick={loadUserAPIKeyStatus} className="retry-btn">
            Retry
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className={`ai-provider-settings ${className}`}>
      <h2>Check a model for your work</h2>
      <p className="description">
        Choose one approved provider. Saving a key does not override policy.
        Select Test Connection, then Run sample check if available. The sample
        may use paid credits. If the answer is wrong, try another eligible model.
        Review the first result on your own task before relying on it.
      </p>
      {userStatus && (
        <p className="mb-3 underline">
          <a href="#provider-status">Go to provider checks</a>
        </p>
      )}

      <div className="summary-card provider-policy-section">
        <div className="provider-header">
          <div>
            <h3>Where Atom may send requests</h3>
            <p className="detail">
              This policy is enforced for replies, planning, pins, retries, and
              fallback. Saved keys are never deleted by changing it.
            </p>
          </div>
          <div className={`status-badge ${policy?.managed_by_env ? "not-configured" : "success"}`}>
            {policy?.managed_by_env ? "Managed by this installation" : "Saved policy"}
          </div>
        </div>

        {policy?.managed_by_env && (
          <div className="error-message">
            An environment override controls this installation. The controls
            below are read-only; a UI save will not take effect.
          </div>
        )}
        {policy?.error && (
          <div className="error-message">
            Policy error: {policy.error}. Requests fail closed until this is fixed.
          </div>
        )}
        {policyError && <div className="error-message">{policyError}</div>}

        <div className="policy-options" style={{ marginTop: 12 }}>
          <label className="policy-option">
            <input
              type="radio"
              name="provider-policy-mode"
              checked={policyMode === "automatic"}
              disabled={policy?.managed_by_env}
              onChange={() => setPolicyMode("automatic")}
            />
            <span>
              <strong>Automatic among enabled providers</strong>
              <span className="detail">
                Any enabled provider may receive request content. Preferred
                is an order, not a guarantee.
              </span>
            </span>
          </label>
          <label className="policy-option">
            <input
              type="radio"
              name="provider-policy-mode"
              checked={policyMode === "selected"}
              disabled={policy?.managed_by_env}
              onChange={() => setPolicyMode("selected")}
            />
            <span>
              <strong>Only selected providers</strong>
              <span className="detail">
                Fallback is confined to this set. If none is usable, Atom
                reports an unavailable route instead of sending elsewhere.
              </span>
            </span>
          </label>
        </div>

        {policyMode === "selected" && (
          <div className="policy-provider-grid" style={{ marginTop: 10 }}>
            {Object.entries(userStatus?.status || {})
              .filter(([id, s]) => s.configured || id === "ollama")
              .map(([id, s]) => (
                <label key={id} className="policy-provider-option">
                  <input
                    type="checkbox"
                    checked={policyAllowed.includes(id)}
                    disabled={policy?.managed_by_env}
                    onChange={(e) => {
                      setPolicyAllowed((prev) => e.target.checked
                        ? Array.from(new Set([...prev, id]))
                        : prev.filter((p) => p !== id));
                      if (!e.target.checked && policyPreferred === id) {
                        setPolicyPreferred("");
                      }
                    }}
                  />
                  <span>{providerDisplayName(id, s)}</span>
                  {!s.configured && id === "ollama" && (
                    <span className="detail"> (local, no key)</span>
                  )}
                </label>
              ))}
            {Object.entries(userStatus?.status || {})
              .filter(([id, s]) => s.configured || id === "ollama").length === 0 && (
              <p className="detail">Save a provider key first.</p>
            )}
          </div>
        )}

        <div className="policy-preferred" style={{ marginTop: 12 }}>
          <label htmlFor="policy-preferred-provider">
            <strong>Preferred provider</strong> (optional)
          </label>
          <span className="detail" style={{ display: "block", marginBottom: 4 }}>
            The first eligible route. Capability, access, local-only, and
            billing checks still apply; this is not a guarantee.
          </span>
          <select
            id="policy-preferred-provider"
            value={policyPreferred}
            disabled={policy?.managed_by_env}
            onChange={(e) => {
              const next = e.target.value;
              setPolicyPreferred(next);
              if (next) {
                const defaultModel =
                  userStatus?.status[next]?.provider_info.models[0] || "";
                setPolicyPreferredModel((prev) => prev || defaultModel);
              } else {
                setPolicyPreferredModel("");
              }
            }}
            className="key-input"
            style={{ maxWidth: 320 }}
          >
            <option value="">No preferred provider</option>
            {(policyMode === "selected" ? policyAllowed : Object.keys(userStatus?.status || {}))
              .filter((id) => id === "ollama" || userStatus?.status[id]?.configured)
              .map((id) => {
                const optionStatus = userStatus?.status[id];
                return (
                  <option key={id} value={id}>
                    {optionStatus
                      ? providerDisplayName(id, optionStatus)
                      : id}
                  </option>
                );
              })}
          </select>
          {(policyPreferred || policyOnlyModel) && (
            <div style={{ marginTop: 8 }}>
              {policyPreferred && (
                <>
                  <label htmlFor="policy-preferred-model">
                    <strong>Preferred model</strong>
                  </label>
                  <input
                    id="policy-preferred-model"
                    className="key-input"
                    value={policyPreferredModel}
                    disabled={policy?.managed_by_env}
                    onChange={(e) => setPolicyPreferredModel(e.target.value)}
                    placeholder="e.g. llama3.1:8b"
                    style={{ display: "block", maxWidth: 320, marginTop: 4 }}
                  />
                </>
              )}
              {(policyOnlyModel
                || (policyMode === "selected"
                  && policyPreferred && policyPreferredModel)) && (
                <div style={{ marginTop: policyPreferred ? 8 : 0 }}>
                  <label
                    className="policy-option"
                    htmlFor="policy-only-model"
                  >
                    <input
                      id="policy-only-model"
                      type="checkbox"
                      checked={policyOnlyModel}
                      disabled={
                        policy?.managed_by_env || policyLockedRoutes !== null
                      }
                      onChange={(e) => setPolicyOnlyModel(e.target.checked)}
                    />
                    <span>
                      <strong>Use only this model</strong>
                    </span>
                  </label>
                </div>
              )}
            </div>
          )}
          {policyLockedRoutes !== null && (
            <span
              className="detail"
              style={{ display: "block", marginTop: 2 }}
            >
              A different stored route allowlist is active. It is preserved
              when you save other changes and cannot be changed here.
            </span>
          )}
        </div>

        <div className="detail" style={{ marginTop: 10 }}>
          {policyOnlyModel || policyLockedRoutes !== null ? (
            <>
              <strong>Model routing:</strong>{" "}
              {policyOnlyModel
                ? "Uses the preferred model when it meets the task requirements."
                : policyLockedRoutes?.length
                  ? "Uses the saved model routes."
                  : "The saved route list allows no models."}
            </>
          ) : (
            <>
              <strong>Fallback:</strong>{" "}
              {policyMode === "selected"
                ? `only ${policyAllowed.length
                    ? policyAllowed.join(", ")
                    : "the selected set (currently empty — requests will be unavailable)"}.`
                : "any enabled provider from the saved BYOK store."}
            </>
          )}
        </div>

        <div className="provider-actions" style={{ marginTop: 12 }}>
          <button
            className="save-btn"
            onClick={saveProviderPolicy}
            disabled={policySaving || policy?.managed_by_env}
          >
            {policySaving ? "Saving..." : "Save Routing Policy"}
          </button>
          {policy?.revision && (
            <span className="detail" style={{ alignSelf: "center" }}>
              Effective revision {policy.revision}
              {policy.source ? ` · source: ${policy.source}` : ""}
            </span>
          )}
        </div>
      </div>

      {/* Satellite Key Section */}
      <div className="satellite-key-section">
        <div className="summary-card">
          <div className="provider-header">
            <div>
              <h3>Satellite Platform Key</h3>
              <p className="detail">Connect your local machine using the Atom Satellite bridge.</p>
            </div>
          </div>
          <div className="key-input-section" style={{ marginTop: '10px' }}>
            <div style={{ display: 'flex', gap: '10px' }}>
              <input
                type={showSatelliteKey ? "text" : "password"}
                value={satelliteKey || "Loading..."}
                readOnly
                className="key-input"
                style={{ flex: 1 }}
              />
              <button
                onClick={() => setShowSatelliteKey(!showSatelliteKey)}
                className="update-btn"
                style={{ width: '100px' }}
              >
                {showSatelliteKey ? "Hide" : "Show"}
              </button>
              <button
                onClick={rotateSatelliteKey}
                disabled={rotatingKey}
                className="delete-btn"
                style={{ width: '100px' }}
              >
                {rotatingKey ? "..." : "Rotate"}
              </button>
            </div>

            {/* Browser Automation Setup */}
            <div className="satellite-automation">
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', justifyContent: 'space-between', alignItems: 'center', marginBottom: '10px' }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <h4 style={{ margin: 0, fontSize: '14px' }}>Browser Automation</h4>
                  <p className="detail" style={{ fontSize: '11px', margin: '2px 0 0 0' }}>
                    Setup Chromium and required libraries for local web exploration.
                  </p>
                </div>
                <button
                  onClick={handleInitializeBrowser}
                  disabled={installStatus === 'installing' || installStatus === 'success'}
                  className={installStatus === 'success' ? "test-btn" : "save-btn"}
                  style={{
                    padding: '6px 12px',
                    fontSize: '12px',
                    minWidth: '120px'
                  }}
                >
                  {installStatus === 'installing' ? "Initializing..." : installStatus === 'success' ? "Ready" : "Setup Browser"}
                </button>
              </div>

              {installStatus !== 'idle' && (
                <div style={{
                  background: '#1a202c',
                  color: '#68d391',
                  padding: '12px',
                  borderRadius: '6px',
                  fontFamily: '\'Courier New\', Courier, monospace',
                  fontSize: '10px',
                  maxHeight: '120px',
                  overflowY: 'auto',
                  whiteSpace: 'pre-wrap',
                  border: '1px solid #2d3748',
                  marginTop: '10px'
                }}>
                  {installLogs}
                </div>
              )}
            </div>

            <div className="satellite-info">
              <p className="satellite-info-title">
                💡 Human-in-the-loop:
              </p>
              <p>
                The agent&apos;s browser window is visible locally so you can assist with MFA or initial logins. Results are saved to a persistent profile.
              </p>
            </div>
            <p className="detail" style={{ fontSize: '10px', marginTop: '5px' }}>
              Use this key with the <code>--key</code> flag when running <code>atom_satellite.py</code>.
            </p>
          </div>
        </div>
      </div>

      {userStatus && (
        <div className="status-summary" id="provider-status">
          <div className="summary-card">
            <h3>Provider Status</h3>
            <div
              className="provider-filter"
              role="search"
              aria-label="Filter providers"
            >
              <label
                className="provider-filter-label"
                htmlFor="provider-filter-input"
              >
                Filter providers by name, ID, or model
              </label>
              <div className="provider-filter-row">
                <input
                  ref={providerFilterInputRef}
                  id="provider-filter-input"
                  type="search"
                  className={`provider-filter-input${
                    providerFilter.length > 0
                      ? " provider-filter-input--clear"
                      : ""
                  }`}
                  placeholder="Name, ID, or model"
                  value={providerFilter}
                  onChange={(event) =>
                    setProviderFilter(event.target.value)
                  }
                  aria-controls="provider-categories"
                  autoComplete="off"
                  spellCheck={false}
                  style={{ fontSize: 16 }}
                />
                {providerFilter.length > 0 && (
                  <button
                    type="button"
                    className="cancel-btn provider-filter-clear"
                    onClick={clearProviderFilter}
                  >
                    Clear
                  </button>
                )}
              </div>
              <div className="provider-filter-meta">
                <span
                  className="provider-filter-count"
                  aria-live="polite"
                  aria-atomic="true"
                >
                  Showing {filteredProviderCount} of {totalProviderCount}{" "}
                  {totalProviderCount === 1 ? "provider" : "providers"}
                </span>
              </div>
            </div>
            <div className="summary-stats">
              <div className="stat">
                <span className="stat-number">
                  {userStatus.summary.total_configured}
                </span>
                <span className="stat-label">Configured</span>
              </div>
              <div className="stat">
                <span className="stat-number">
                  {userStatus.summary.total_working}
                </span>
                <span className="stat-label">Connections checked</span>
              </div>
              <div className="stat">
                <span className="stat-number">
                  {userStatus.summary.total_available}
                </span>
                <span className="stat-label">Available</span>
              </div>
            </div>
          </div>
        </div>
      )}

      <div id="provider-categories">
        {noProvidersMatch && (
          <div className="provider-filter-empty" role="status">
            <p className="provider-filter-empty-title">
              No providers match “{providerFilter.trim()}”.
            </p>
            <p className="detail">
              Try another provider name, ID, or model. API keys and other
              credentials are never searched.
            </p>
          </div>
        )}
        {!noProvidersMatch && ["Core Intelligence", "Vision & Extraction", "Specialized & Alternatives"].map(category => {
          const providersInCategory = filteredProviderEntries.filter(
            ([_, status]) => getProviderCategory(status.provider_info.capabilities) === category
          );

          if (providersInCategory.length === 0) return null;

          return (
          <div key={category} className="category-section">
            <h3 className="category-title">{category}</h3>
            <div className="providers-grid">
              {providersInCategory.map(([provider, status]) => {
                const providerExcluded = policy?.mode === "selected"
                  && !policy.allowed_providers.includes(provider);
                const configuredModelUnavailable =
                  isConfiguredModelUnavailable(status);
                const offer = sampleOffers[provider];
                const result = sampleResults[provider];
                const resultCopy = starterCheckCopyForProvider(provider, result);
                const recoveryModel = offer && result
                  ? starterRecoveryModel(
                      provider,
                      offer.selectedModel,
                      offer.starterSuggestion,
                      offer.starterAlternative,
                      result,
                    )
                  : null;
                return (
                <div
                  key={provider}
                  className={`provider-card ${status.configured ? "configured" : "not-configured"}`}
                >
                  <div className="provider-header">
                    <h3>{providerDisplayName(provider, status)}</h3>
                    <div
                      className={`status-badge ${
                        status.check?.success
                          ? "success"
                          : status.check
                            ? "error"
                            : status.configured
                              ? "not-configured"
                              : "not-configured"
                      }`}
                    >
                      {status.check
                        ? status.check.success
                          ? `Connection checked${
                              status.check.at
                                ? ` · ${new Date(status.check.at).toLocaleString()}`
                                : ""
                            }`
                          : status.check.status === "authentication_failed"
                            ? "Authentication failed"
                            : status.check.status === "usage_limit"
                              ? "Usage limit reached"
                              : "Unavailable"
                        : status.configured
                          ? "Key saved — not checked"
                          : "Not configured"}
                    </div>
                  </div>

                  <p className="provider-description">
                    {status.provider_info.description}
                  </p>

                  <ProviderUsageNote providerId={provider} />

                  <div className="provider-details">
                    <div className="detail">
                      <strong>Models:</strong>{" "}
                      {status.provider_info.models.join(", ")}
                    </div>
                    <div className="detail">
                      <strong>Capabilities:</strong>{" "}
                      {status.provider_info.capabilities.join(", ")}
                    </div>
                    {providerExcluded && (
                      <div className="detail">
                        Enabled, excluded by routing policy
                      </div>
                    )}
                  </div>

                  {status.check && !status.check.success && (
                    <div className="error-message">
                      {status.check.message}
                    </div>
                  )}

                  {configuredModelUnavailable && (
                    <div
                      className="error-message configured-model-warning"
                      role="alert"
                    >
                      <strong>Configured model unavailable</strong>
                      <p className="detail">
                        Update the model or provider, then Test Connection
                        again to recheck. Testing another model does not change
                        your default.
                      </p>
                    </div>
                  )}

                  {provider === "ollama"
                    && status.check
                    && !status.check.success
                    && status.check.status === "unavailable" && (
                    <p className="detail ollama-check-hint">
                      Check that Ollama is running and that model storage is
                      connected and readable, then Test Connection again or
                      choose an approved provider.
                    </p>
                  )}

                  <div className="provider-actions">
                    {!status.configured || showKeyInput[provider] ? (
                      <div className="key-input-section">
                        <input
                          type="password"
                          aria-label={`API key for ${providerDisplayName(provider, status)}`}
                          placeholder="Enter API key"
                          value={apiKeys[provider] || ""}
                          onChange={(e) =>
                            handleKeyChange(provider, e.target.value)
                          }
                          className="key-input"
                        />
                        <div className="key-actions">
                          <button
                            onClick={() =>
                              saveAPIKey(provider, apiKeys[provider] || "")
                            }
                            disabled={!apiKeys[provider] || saving === provider}
                            className="save-btn"
                          >
                            {saving === provider ? "Saving..." : "Save Key"}
                          </button>
                          {status.configured && (
                            <button
                              onClick={() => toggleKeyInput(provider)}
                              className="cancel-btn"
                            >
                              Cancel
                            </button>
                          )}
                        </div>
                      </div>
                    ) : (
                      <div className="configured-actions">
                        <button
                          onClick={() => testAPIKey(provider)}
                          disabled={testing === provider}
                          className="test-btn"
                        >
                          {testing === provider ? "Testing..." : "Test Connection"}
                        </button>
                        <button
                          onClick={() => toggleKeyInput(provider)}
                          className="update-btn"
                        >
                          Update Key
                        </button>
                        <button
                          onClick={() => deleteAPIKey(provider)}
                          className="delete-btn"
                        >
                          Remove
                        </button>
                      </div>
                    )}

                    {status.configured
                      && !showKeyInput[provider]
                      && policy?.mode !== "invalid"
                      && !providerExcluded
                      && offer && (
                      <div className="sample-check">
                        <div className="detail">
                          <strong>Synthetic sample check</strong>: This sends
                          one synthetic request and may incur charges. Testing
                          another model does not change your default model.
                        </div>
                        {!offer.selectedModel &&
                          offer.configuredModel &&
                          !offer.models.includes(offer.configuredModel) && (
                            <p className="detail">
                              {SAMPLE_MODEL_UNCONFIRMED_GUIDANCE}
                            </p>
                          )}
                        {!offer.selectedModel &&
                          offer.starterSelectionRequired &&
                          !offer.configuredModel && (
                            <p className="detail">
                              {STARTER_SELECTION_REQUIRED_GUIDANCE}
                            </p>
                          )}
                        <select
                          aria-label={`Sample model for ${provider}`}
                          className="key-input"
                          value={offer.selectedModel}
                          onChange={(e) =>
                            handleSampleModelChange(provider, e.target.value)
                          }
                          disabled={sampleRunning !== null}
                        >
                          {!offer.selectedModel && (
                            <option value="" disabled>
                              Select a model to test
                            </option>
                          )}
                          {offer.models.map((model) => (
                            <option key={model} value={model}>
                              {model}
                            </option>
                          ))}
                        </select>
                        {offer.starterSuggestion
                          && offer.selectedModel === offer.starterSuggestion && (
                          <p className="detail">
                            {STARTER_SUGGESTION_GUIDANCE}
                          </p>
                        )}
                        <button
                          type="button"
                          className="test-btn"
                          onClick={() => runSampleCheck(provider, offer)}
                          disabled={
                            sampleRunning !== null
                            || !offer.selectedModel
                          }
                        >
                          {sampleRunning === provider
                            ? "Running sample..."
                            : "Run sample check"}
                        </button>
                        {result && resultCopy && (
                          <div className="sample-result" role="status">
                            <div
                              className={`status-badge ${resultCopy.className}`}
                            >
                              {resultCopy.title}
                            </div>
                            <p className="detail">
                              {resultCopy.description}
                            </p>
                            {recoveryModel && (
                              <div className="starter-recovery">
                                <p className="detail">
                                  {recoveryModel} is from the same provider and
                                  ranked for planning. Selecting it does not run
                                  the sample. Use Run sample check separately.
                                </p>
                                <button
                                  type="button"
                                  className="update-btn"
                                  onClick={() =>
                                    handleSampleModelChange(
                                      provider,
                                      recoveryModel,
                                    )
                                  }
                                  disabled={sampleRunning !== null}
                                >
                                  Select {recoveryModel} for the next sample
                                </button>
                              </div>
                            )}
                            <p className="detail">
                              <strong>Selected target:</strong>{" "}
                              {provider} / {offer.selectedModel}
                            </p>
                          </div>
                        )}
                        {result?.kind === "passed" &&
                          result.provider &&
                          result.model && (
                            <ModelTaskCheck
                              provider={result.provider}
                              model={result.model}
                            />
                          )}
                        {sampleErrors[provider] && (
                          <div className="error-message">
                            {sampleErrors[provider]}
                          </div>
                        )}
                      </div>
                    )}

                    <a
                      href={status.provider_info.acquisition_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="get-key-link"
                    >
                      Provider site
                    </a>
                  </div>
                </div>
                );
              })}
            </div>
          </div>
          );
        })}
      </div>

      <style>{`
        .ai-provider-settings {
          --ai-text: #1f2937;
          --ai-heading: #111827;
          --ai-muted: #4b5563;
          --ai-surface: #ffffff;
          --ai-surface-muted: #f8f9fa;
          --ai-border: #d1d5db;
          --ai-input-bg: #ffffff;
          --ai-input-border: #6b7280;
          --ai-placeholder: #6b7280;
          --ai-link: #1d4ed8;
          --ai-accent: #1d4ed8;
          --ai-badge-success-bg: #d1fae5;
          --ai-badge-success-text: #065f46;
          --ai-badge-error-bg: #fee2e2;
          --ai-badge-error-text: #991b1b;
          --ai-badge-neutral-bg: #e5e7eb;
          --ai-badge-neutral-text: #374151;
          --ai-error-bg: #fee2e2;
          --ai-error-text: #991b1b;
          --ai-info-bg: #eff6ff;
          --ai-info-border: #bfdbfe;
          color-scheme: light;
          color: var(--ai-text);
          overflow-wrap: anywhere;
          max-width: 1200px;
          margin: 0 auto;
          padding: 20px;
        }

        .dark .ai-provider-settings,
        [data-theme="dark"] .ai-provider-settings {
          --ai-text: #e5e7eb;
          --ai-heading: #f9fafb;
          --ai-muted: #cbd5e1;
          --ai-surface: #1f2937;
          --ai-surface-muted: #111827;
          --ai-border: #4b5563;
          --ai-input-bg: #111827;
          --ai-input-border: #6b7280;
          --ai-placeholder: #9ca3af;
          --ai-link: #93c5fd;
          --ai-accent: #93c5fd;
          --ai-badge-success-bg: #064e3b;
          --ai-badge-success-text: #a7f3d0;
          --ai-badge-error-bg: #7f1d1d;
          --ai-badge-error-text: #fecaca;
          --ai-badge-neutral-bg: #374151;
          --ai-badge-neutral-text: #e5e7eb;
          --ai-error-bg: #7f1d1d;
          --ai-error-text: #fecaca;
          --ai-info-bg: #172554;
          --ai-info-border: #1e40af;
          color-scheme: dark;
        }

        @media (prefers-color-scheme: dark) {
          :root:not(.light):not([data-theme="light"]) .ai-provider-settings {
            --ai-text: #e5e7eb;
            --ai-heading: #f9fafb;
            --ai-muted: #cbd5e1;
            --ai-surface: #1f2937;
            --ai-surface-muted: #111827;
            --ai-border: #4b5563;
            --ai-input-bg: #111827;
            --ai-input-border: #6b7280;
            --ai-placeholder: #9ca3af;
            --ai-link: #93c5fd;
            --ai-accent: #93c5fd;
            --ai-badge-success-bg: #064e3b;
            --ai-badge-success-text: #a7f3d0;
            --ai-badge-error-bg: #7f1d1d;
            --ai-badge-error-text: #fecaca;
            --ai-badge-neutral-bg: #374151;
            --ai-badge-neutral-text: #e5e7eb;
            --ai-error-bg: #7f1d1d;
            --ai-error-text: #fecaca;
            --ai-info-bg: #172554;
            --ai-info-border: #1e40af;
            color-scheme: dark;
          }
        }

        .ai-provider-settings h2,
        .ai-provider-settings h3,
        .ai-provider-settings h4 {
          color: var(--ai-heading);
        }

        .ai-provider-settings a {
          color: var(--ai-link);
        }

        .ai-provider-settings input[type="radio"],
        .ai-provider-settings input[type="checkbox"] {
          accent-color: var(--ai-accent);
        }

        .ai-provider-settings .description {
          color: var(--ai-muted);
          margin-bottom: 30px;
        }

        .ai-provider-settings .satellite-key-section {
          margin-bottom: 30px;
        }

        .ai-provider-settings .satellite-automation {
          margin-top: 15px;
          border-top: 1px solid var(--ai-border);
          padding-top: 15px;
        }

        .ai-provider-settings .satellite-info {
          margin-top: 15px;
          background: var(--ai-info-bg);
          border: 1px solid var(--ai-info-border);
          border-radius: 8px;
          padding: 10px;
        }

        .ai-provider-settings .satellite-info p {
          margin: 0;
          font-size: 0.75rem;
          color: var(--ai-text);
        }

        .ai-provider-settings .satellite-info .satellite-info-title {
          color: var(--ai-link);
          font-weight: 700;
        }

        .ai-provider-settings .category-section {
          margin-bottom: 40px;
        }

        .ai-provider-settings .category-title {
          font-size: 1.5rem;
          color: var(--ai-heading);
          margin-bottom: 20px;
          padding-bottom: 10px;
          border-bottom: 2px solid var(--ai-border);
        }

        .ai-provider-settings .status-summary {
          margin-bottom: 30px;
        }

        .ai-provider-settings .summary-card {
          background: var(--ai-surface-muted);
          border-radius: 8px;
          padding: 20px;
          border: 1px solid var(--ai-border);
          color: var(--ai-text);
        }

        .ai-provider-settings .summary-card h3 {
          margin: 0 0 15px 0;
          color: var(--ai-heading);
        }

        .ai-provider-settings .provider-policy-section {
          margin-bottom: 24px;
        }

        .ai-provider-settings .policy-options {
          display: flex;
          flex-direction: column;
          gap: 10px;
        }

        .ai-provider-settings .policy-option,
        .ai-provider-settings .policy-provider-option {
          display: flex;
          gap: 8px;
          align-items: flex-start;
          cursor: pointer;
          color: var(--ai-text);
        }

        .ai-provider-settings .policy-option .detail {
          display: block;
          margin-top: 2px;
          color: var(--ai-muted);
          font-size: 0.9rem;
        }

        .ai-provider-settings .policy-provider-grid {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
          gap: 8px 16px;
        }

        .ai-provider-settings .policy-provider-option {
          align-items: center;
        }

        .ai-provider-settings .summary-stats {
          display: grid;
          grid-template-columns: repeat(3, minmax(0, 1fr));
          gap: 12px;
        }

        .ai-provider-settings .stat {
          min-width: 0;
          text-align: center;
        }

        .ai-provider-settings .stat-number {
          display: block;
          font-size: 2rem;
          font-weight: bold;
          color: var(--ai-accent);
        }

        .ai-provider-settings .stat-label {
          display: block;
          font-size: 0.9rem;
          color: var(--ai-muted);
        }

        .ai-provider-settings .providers-grid {
          display: grid;
          grid-template-columns: repeat(auto-fill, minmax(min(400px, 100%), 1fr));
          gap: 20px;
        }

        .ai-provider-settings .provider-card {
          min-width: 0;
          border: 1px solid var(--ai-border);
          border-radius: 8px;
          padding: 20px;
          background: var(--ai-surface);
          color: var(--ai-text);
        }

        .ai-provider-settings .provider-card.configured {
          border-left: 4px solid #16a34a;
        }

        .ai-provider-settings .provider-card.not-configured {
          border-left: 4px solid #6b7280;
        }

        .ai-provider-settings .provider-header {
          display: flex;
          flex-wrap: wrap;
          justify-content: space-between;
          align-items: flex-start;
          gap: 8px;
          margin-bottom: 10px;
        }

        .ai-provider-settings .provider-header > * {
          min-width: 0;
        }

        .ai-provider-settings .provider-header h3 {
          margin: 0;
          color: var(--ai-heading);
          overflow-wrap: anywhere;
        }

        .ai-provider-settings .status-badge {
          max-width: 100%;
          overflow-wrap: anywhere;
          padding: 4px 8px;
          border-radius: 4px;
          font-size: 0.8rem;
          font-weight: bold;
        }

        .ai-provider-settings .status-badge.success {
          background: var(--ai-badge-success-bg);
          color: var(--ai-badge-success-text);
        }

        .ai-provider-settings .status-badge.error {
          background: var(--ai-badge-error-bg);
          color: var(--ai-badge-error-text);
        }

        .ai-provider-settings .status-badge.not-configured {
          background: var(--ai-badge-neutral-bg);
          color: var(--ai-badge-neutral-text);
        }

        .ai-provider-settings .provider-description {
          color: var(--ai-muted);
          margin-bottom: 15px;
          line-height: 1.4;
          overflow-wrap: anywhere;
        }

        .ai-provider-settings .provider-details {
          margin-bottom: 15px;
          color: var(--ai-text);
        }

        .ai-provider-settings .detail {
          margin-bottom: 5px;
          font-size: 0.9rem;
          color: var(--ai-muted);
          overflow-wrap: anywhere;
        }

        .ai-provider-settings .provider-details .detail {
          color: var(--ai-text);
        }

        .ai-provider-settings .provider-details .detail strong {
          color: var(--ai-heading);
        }

        .ai-provider-settings .provider-actions {
          display: flex;
          flex-direction: column;
          gap: 10px;
          min-width: 0;
        }

        .ai-provider-settings .provider-actions button,
        .ai-provider-settings .provider-actions .key-input {
          max-width: 100%;
          box-sizing: border-box;
        }

        .ai-provider-settings .key-input-section {
          display: flex;
          flex-direction: column;
          gap: 10px;
        }

        .ai-provider-settings .key-input {
          min-width: 0;
          max-width: 100%;
          box-sizing: border-box;
          padding: 8px 12px;
          border: 1px solid var(--ai-input-border);
          border-radius: 4px;
          background: var(--ai-input-bg);
          color: var(--ai-text);
          font-family: monospace;
        }

        .ai-provider-settings .key-input::placeholder {
          color: var(--ai-placeholder);
          opacity: 1;
        }

        .ai-provider-settings .key-actions {
          display: flex;
          gap: 10px;
        }

        .ai-provider-settings .configured-actions {
          display: flex;
          gap: 10px;
          flex-wrap: wrap;
        }

        .ai-provider-settings .sample-check {
          display: flex;
          flex-direction: column;
          gap: 8px;
          min-width: 0;
          padding-top: 10px;
          border-top: 1px solid var(--ai-border);
        }

        .ai-provider-settings .sample-check .key-input {
          width: 100%;
          max-width: 100%;
          min-width: 0;
          box-sizing: border-box;
        }

        .ai-provider-settings .sample-check button {
          max-width: 100%;
          box-sizing: border-box;
        }

        .ai-provider-settings .sample-check .detail,
        .ai-provider-settings .sample-check .error-message {
          overflow-wrap: anywhere;
        }

        .ai-provider-settings .sample-result {
          display: flex;
          flex-direction: column;
          gap: 6px;
          min-width: 0;
        }

        .ai-provider-settings .sample-result .status-badge {
          align-self: flex-start;
          max-width: 100%;
          overflow-wrap: anywhere;
        }

        .ai-provider-settings button {
          padding: 8px 16px;
          border: none;
          border-radius: 4px;
          cursor: pointer;
          font-size: 0.9rem;
        }

        .ai-provider-settings button:disabled {
          opacity: 0.6;
          cursor: not-allowed;
        }

        .ai-provider-settings .save-btn {
          background: #1d4ed8;
          color: #ffffff;
        }

        .ai-provider-settings .test-btn {
          background: #15803d;
          color: #ffffff;
        }

        .ai-provider-settings .update-btn {
          background: #ffc107;
          color: #212529;
        }

        .ai-provider-settings .delete-btn {
          background: #b91c1c;
          color: #ffffff;
        }

        .ai-provider-settings .cancel-btn {
          background: #4b5563;
          color: #ffffff;
        }

        .ai-provider-settings .get-key-link {
          color: var(--ai-link);
          text-decoration: none;
          font-size: 0.9rem;
          align-self: flex-start;
        }

        .ai-provider-settings .get-key-link:hover {
          text-decoration: underline;
        }

        .ai-provider-settings .error-message {
          background: var(--ai-error-bg);
          color: var(--ai-error-text);
          padding: 8px 12px;
          border-radius: 4px;
          font-size: 0.9rem;
          margin-bottom: 10px;
        }

        .ai-provider-settings .configured-model-warning p {
          margin: 4px 0 0;
        }

        .ai-provider-settings .provider-filter {
          display: flex;
          flex-direction: column;
          gap: 8px;
          margin-bottom: 15px;
        }

        .ai-provider-settings .provider-filter-label {
          font-size: 0.9rem;
          font-weight: 600;
          color: var(--ai-heading);
        }

        .ai-provider-settings .provider-filter-row {
          display: flex;
          flex-wrap: wrap;
          gap: 8px;
          align-items: center;
        }

        .ai-provider-settings .provider-filter-input {
          flex: 1 1 180px;
          width: auto;
          height: 44px;
          min-height: 44px;
          min-width: 0;
          box-sizing: border-box;
          padding: 8px 12px;
          border: 1px solid var(--ai-input-border);
          border-radius: 4px;
          background: var(--ai-input-bg);
          color: var(--ai-text);
          font-family: inherit;
          font-size: 16px;
          line-height: 1.3;
        }

        .ai-provider-settings .provider-filter-input::placeholder {
          color: var(--ai-placeholder);
          opacity: 1;
        }

        .ai-provider-settings .provider-filter-input:focus-visible {
          outline: 2px solid var(--ai-accent);
          outline-offset: 1px;
        }

        .ai-provider-settings .provider-filter-input--clear::-webkit-search-cancel-button {
          -webkit-appearance: none;
          appearance: none;
          display: none;
        }

        .ai-provider-settings .provider-filter-clear {
          flex: 0 0 auto;
          padding: 8px 12px;
          min-height: 44px;
        }

        .ai-provider-settings .provider-filter-meta {
          display: flex;
          flex-wrap: wrap;
          gap: 4px 8px;
          align-items: baseline;
          font-size: 0.85rem;
          color: var(--ai-muted);
        }

        .ai-provider-settings .provider-filter-empty {
          border: 1px dashed var(--ai-border);
          border-radius: 8px;
          padding: 20px;
          background: var(--ai-surface-muted);
          color: var(--ai-text);
        }

        .ai-provider-settings .provider-filter-empty p {
          margin: 0 0 6px;
        }

        .ai-provider-settings .provider-filter-empty-title {
          font-weight: 600;
          color: var(--ai-heading);
        }

        .ai-provider-settings .provider-filter-empty .detail {
          margin-bottom: 0;
          color: var(--ai-muted);
        }

        .ai-provider-settings .loading {
          text-align: center;
          padding: 40px;
          color: var(--ai-muted);
        }

        .ai-provider-settings .retry-btn {
          margin-left: 10px;
          background: #1d4ed8;
          color: #ffffff;
          padding: 5px 10px;
          border: none;
          border-radius: 4px;
          cursor: pointer;
        }

        @media (max-width: 768px) {
          .ai-provider-settings .providers-grid {
            grid-template-columns: minmax(0, 1fr);
          }

          .ai-provider-settings .configured-actions {
            flex-direction: column;
          }
        }

        @media (max-width: 480px) {
          .ai-provider-settings {
            padding: 16px;
          }

          .ai-provider-settings .key-input {
            font-size: 16px;
          }

          .ai-provider-settings .summary-card {
            padding: 14px;
          }

          .ai-provider-settings .summary-stats {
            gap: 8px;
          }

          .ai-provider-settings .stat-number {
            font-size: 1.5rem;
          }
        }
      `}</style>
    </div>
  );
};

export default AIProviderSettings;
