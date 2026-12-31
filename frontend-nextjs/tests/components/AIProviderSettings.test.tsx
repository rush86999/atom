/**
 * AIProviderSettings component tests.
 *
 * Regression coverage for the BYOK settings journey: GET /api/ai/providers
 * is auth-gated AND wraps its payload in the standard ApiResponse envelope
 * ({success, data: {providers}}). The component previously read top-level
 * `providers` with no Authorization header → an error page on /settings/ai.
 */
import React from "react";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import "@testing-library/jest-dom";
import AIProviderSettings from "@/src/components/AIProviders/AIProviderSettings";

const mockToast = jest.fn();

jest.mock("@/components/ui/use-toast", () => ({
  useToast: () => ({ toast: mockToast, dismiss: jest.fn(), toasts: [] }),
}));

const WRAPPED = {
  success: true,
  data: {
    providers: [
      {
        provider: {
          id: "openrouter",
          name: "OpenRouter",
          description: "Unified LLM gateway",
          base_url: "https://openrouter.ai",
          supported_tasks: ["general", "reasoning"],
          model: "auto",
        },
        has_api_keys: false,
        status: "inactive",
        usage: {},
      },
      {
        provider: {
          id: "openai",
          name: "OpenAI",
          description: "GPT models",
          base_url: null,
          supported_tasks: ["general"],
          model: "gpt-5.3",
        },
        has_api_keys: true,
        status: "active",
        usage: {},
      },
    ],
    total_providers: 2,
  },
};

const providerTestResult = (data: Record<string, any> = {}) => ({
  success: true,
  data: {
    ok: true,
    provider: "openai",
    model: "gpt-5.3",
    configured_model_available: true,
    sample_models: ["alpha", "beta"],
    ...data,
  },
});

const sampleResult = (data: Record<string, any> = {}) => ({
  success: true,
  data: {
    passed: true,
    status: "passed",
    provider: "openai",
    model: "alpha",
    ...data,
  },
});

const explicitCheck = (status: string, ok = false) => ({
  last_check_at: "2026-10-24T12:00:00Z",
  last_check_ok: ok,
  last_check_status: status,
  last_check_message: "Provider did not answer the check.",
});

const ollamaProvider = (usage: Record<string, any> = {}) => ({
  provider: {
    id: "ollama",
    name: "Ollama",
    description: "Local models",
    base_url: "http://localhost:11434",
    supported_tasks: ["general"],
    model: "llama3.1:8b",
  },
  has_api_keys: true,
  status: "active",
  usage,
});

const openAIProvider = (usage: Record<string, any> = {}) => ({
  provider: {
    id: "openai",
    name: "OpenAI",
    description: "GPT models",
    base_url: null,
    supported_tasks: ["general"],
    model: "gpt-5.3",
  },
  has_api_keys: true,
  status: "active",
  usage,
});

const providersWith = (...providers: any[]) => ({
  success: true,
  data: { providers, total_providers: providers.length },
});

const catalogProvider = ({
  id,
  name,
  model = `${id}-model`,
  tasks = ["general"],
  hasKeys = false,
  usage = {},
}: {
  id: string;
  name: string;
  model?: string;
  tasks?: string[];
  hasKeys?: boolean;
  usage?: Record<string, any>;
}) => ({
  provider: {
    id,
    name,
    description: `${name} provider`,
    base_url: `https://${id}.example.com`,
    supported_tasks: tasks,
    model,
  },
  has_api_keys: hasKeys,
  status: hasKeys ? "active" : "inactive",
  usage,
});

const selectedPolicy = (
  allowedProviders: string[],
  preferred: { provider: string; model: string } | null = null
) => ({
  success: true,
  data: {
    policy: {
      mode: "selected",
      allowed_providers: allowedProviders,
      preferred,
      source: "db",
      managed_by_env: false,
      revision: "rev-filter",
      error: null,
      scope: "installation",
    },
  },
});

type FetchSetup = {
  providers?: any;
  policy?: any;
  test?: any;
  testResponse?: any;
  sample?: any;
  sampleResponse?: any;
};

const setupFetch = (options: FetchSetup = {}) => {
  const fetchMock = jest.fn((url: string) => {
    const target = String(url);
    if (target.includes("/ai/provider-policy")) {
      if (options.policy) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => options.policy,
        });
      }
      return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
    }
    if (target.includes("/starter-check")) {
      return Promise.resolve(
        options.sampleResponse ?? {
          ok: true,
          json: async () => options.sample ?? sampleResult(),
        }
      );
    }
    if (/\/ai\/providers\/[^/]+\/test\/?$/.test(target)) {
      return Promise.resolve(
        options.testResponse ?? {
          ok: true,
          json: async () => options.test ?? providerTestResult(),
        }
      );
    }
    if (target.includes("/ai/providers")) {
      return Promise.resolve({
        ok: true,
        json: async () => options.providers ?? WRAPPED,
      });
    }
    return Promise.resolve({
      ok: true,
      json: async () => ({ success: true, api_key: "sat" }),
    });
  });
  (global.fetch as jest.Mock) = fetchMock;
  return fetchMock;
};

const callsTo = (fetchMock: jest.Mock, path: string) =>
  fetchMock.mock.calls.filter(([url]: [string]) => String(url).includes(path));

const findProviderCard = async (name = "OpenAI") => {
  const heading = await screen.findByRole("heading", { name });
  let node: HTMLElement | null = heading;
  while (node && node !== document.body) {
    if (within(node).queryAllByRole("button", { name: /test|check/i }).length > 0) {
      return node;
    }
    node = node.parentElement;
  }
  throw new Error(`Provider card for ${name} not found`);
};

const testButton = (card: HTMLElement) =>
  within(card).queryAllByRole("button", { name: /test connection/i })[0] ??
  within(card).queryAllByRole("button", { name: /test/i })[0] ??
  within(card).queryAllByRole("button", { name: /check connection/i })[0] ??
  within(card).getByRole("button", { name: /check/i });

const clickWhenReady = async (element: HTMLElement) => {
  await waitFor(() => expect(element).toBeEnabled());
  fireEvent.click(element);
};

const chooseWhenReady = async (element: HTMLElement, value: string) => {
  await waitFor(() => expect(element).toBeEnabled());
  fireEvent.change(element, { target: { value } });
};

const revealSampleChoices = async () => {
  const card = await findProviderCard();
  await clickWhenReady(testButton(card));
  const select = await screen.findByLabelText("Sample model for openai");
  const run = screen.getByRole("button", { name: "Run sample check" });
  return { card, select, run };
};

const settle = async () => {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
};

const expectTitle = async (title: string) => {
  expect((await screen.findAllByText(title)).length).toBeGreaterThan(0);
};

const expectNoTitle = (title: string) => {
  expect(screen.queryAllByText(title)).toHaveLength(0);
};

const renderSettings = () => render(<AIProviderSettings baseApiUrl="/api" />);

describe("AIProviderSettings", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    window.localStorage.setItem("token", "jwt-123");
  });

  test("renders provider cards from the ApiResponse envelope", async () => {
    (global.fetch as jest.Mock) = jest.fn((url: string) =>
      Promise.resolve({
        ok: true,
        json: async () =>
          String(url).includes("/ai/providers") ? WRAPPED : { api_key: "sat" },
      })
    );

    renderSettings();

    await waitFor(() => {
      expect(screen.getByText("OpenRouter")).toBeInTheDocument();
    });
    expect(screen.getByRole("heading", { name: "OpenAI" })).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument(); // Available stat

    expect(
      screen.getByRole("heading", { name: /check a model for your work/i })
    ).toBeInTheDocument();
    expect(
      screen.getByText(/saving a key does not override policy/i)
    ).toBeInTheDocument();

    const statusLink = screen.getByRole("link", { name: "Go to provider checks" });
    const href = statusLink.getAttribute("href");
    expect(href).toBe("#provider-status");
    expect(document.getElementById(href!.slice(1))).toBeInTheDocument();
  });

  test("sends the Authorization header on the providers fetch", async () => {
    (global.fetch as jest.Mock) = jest.fn(() =>
      Promise.resolve({ ok: true, json: async () => WRAPPED })
    );

    renderSettings();

    await waitFor(() => {
      expect(screen.getByText("OpenRouter")).toBeInTheDocument();
    });
    const call = (global.fetch as jest.Mock).mock.calls.find(([url]: [string]) =>
      String(url).includes("/ai/providers")
    );
    expect(call[1].headers.Authorization).toBe("Bearer jwt-123");
  });

  test("still renders when the backend returns the legacy unwrapped shape", async () => {
    (global.fetch as jest.Mock) = jest.fn((url: string) =>
      Promise.resolve({
        ok: true,
        json: async () =>
          String(url).includes("/ai/providers") ? WRAPPED.data : { api_key: "sat" },
      })
    );

    renderSettings();

    await waitFor(() => {
      expect(screen.getByText("OpenRouter")).toBeInTheDocument();
    });
  });

  test("surfaces the load error with a retry when the fetch fails", async () => {
    (global.fetch as jest.Mock) = jest.fn(() =>
      Promise.resolve({ ok: false, status: 500, json: async () => ({}) })
    );

    renderSettings();

    expect(
      await screen.findByText("Failed to load AI providers")
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });

  test("shows the saved routing policy and persists a selected set", async () => {
    const policy = {
      success: true,
      data: {
        policy: {
          mode: "selected",
          allowed_providers: ["ollama"],
          preferred: { provider: "ollama", model: "llama3.1:8b" },
          source: "db",
          managed_by_env: false,
          revision: "rev-1",
          error: null,
          scope: "installation",
        },
      },
    };
    (global.fetch as jest.Mock) = jest.fn((url: string, init?: any) => {
      if (String(url).includes("/ai/provider-policy")) {
        if (init?.method === "PUT") {
          return Promise.resolve({ ok: true, json: async () => policy });
        }
        return Promise.resolve({ ok: true, json: async () => policy });
      }
      if (String(url).includes("/ai/providers")) {
        return Promise.resolve({ ok: true, json: async () => WRAPPED });
      }
      return Promise.resolve({ ok: true, json: async () => ({ api_key: "sat" }) });
    });

    renderSettings();

    expect(
      await screen.findByText("Where Atom may send requests")
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/Only selected providers/i)).toBeChecked();
    expect(screen.getByText("Key saved — not checked")).toBeInTheDocument();

    const save = screen.getByRole("button", {
      name: /Save Routing Policy/i,
    });
    save.click();
    await waitFor(() => {
      const put = (global.fetch as jest.Mock).mock.calls.find(
        ([url, init]: [string, any]) =>
          String(url).includes("/ai/provider-policy") && init?.method === "PUT"
      );
      expect(put).toBeTruthy();
      const body = JSON.parse(put[1].body);
      expect(body.mode).toBe("selected");
      expect(body.allowed_providers).toContain("ollama");
    });
  });

  test("enables the exact-model checkbox and sends its preferred singleton", async () => {
    const policy = {
      success: true,
      data: {
        policy: {
          mode: "selected",
          allowed_providers: ["ollama"],
          preferred: { provider: "ollama", model: "llama3.1:8b" },
          source: "db",
          managed_by_env: false,
          revision: "rev-1",
          error: null,
          scope: "installation",
        },
      },
    };
    (global.fetch as jest.Mock) = jest.fn((url: string) => {
      if (String(url).includes("/ai/provider-policy")) {
        return Promise.resolve({ ok: true, json: async () => policy });
      }
      if (String(url).includes("/ai/providers")) {
        return Promise.resolve({ ok: true, json: async () => WRAPPED });
      }
      return Promise.resolve({ ok: true, json: async () => ({ api_key: "sat" }) });
    });

    renderSettings();

    const onlyModel = await screen.findByLabelText(/Use only this model/i);
    expect(onlyModel).not.toBeChecked();
    fireEvent.click(onlyModel);
    expect(onlyModel).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: /Save Routing Policy/i }));

    await waitFor(() => {
      const put = (global.fetch as jest.Mock).mock.calls.find(
        ([url, init]: [string, any]) =>
          String(url).includes("/ai/provider-policy") && init?.method === "PUT"
      );
      expect(put).toBeTruthy();
      const body = JSON.parse(put[1].body);
      expect(body.mode).toBe("selected");
      expect(body.allowed_routes).toEqual([
        { provider: "ollama", model: "llama3.1:8b" },
      ]);
    });
  });

  test("preserves an explicit empty allowed_routes array when saving another change", async () => {
    const policy = {
      success: true,
      data: {
        policy: {
          mode: "selected",
          allowed_providers: ["ollama"],
          allowed_routes: [],
          preferred: null,
          source: "db",
          managed_by_env: false,
          revision: "rev-1",
          error: null,
          scope: "installation",
        },
      },
    };
    (global.fetch as jest.Mock) = jest.fn((url: string) => {
      if (String(url).includes("/ai/provider-policy")) {
        return Promise.resolve({ ok: true, json: async () => policy });
      }
      if (String(url).includes("/ai/providers")) {
        return Promise.resolve({ ok: true, json: async () => WRAPPED });
      }
      return Promise.resolve({ ok: true, json: async () => ({ api_key: "sat" }) });
    });

    renderSettings();

    const policyHeading = await screen.findByText(
      "Where Atom may send requests"
    );
    const policySection = policyHeading.closest(
      ".provider-policy-section"
    ) as HTMLElement;
    expect(await within(policySection).findByText(
      /A different stored route allowlist is active/
    )).toBeInTheDocument();
    const openAIAllowed = await within(policySection).findByLabelText(
      /OpenAI/i
    );
    fireEvent.click(openAIAllowed);
    expect(openAIAllowed).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: /Save Routing Policy/i }));

    await waitFor(() => {
      const put = (global.fetch as jest.Mock).mock.calls.find(
        ([url, init]: [string, any]) =>
          String(url).includes("/ai/provider-policy") && init?.method === "PUT"
      );
      expect(put).toBeTruthy();
      const body = JSON.parse(put[1].body);
      expect(body.mode).toBe("selected");
      expect(body.allowed_providers).toContain("openai");
      expect(body.allowed_routes).toEqual([]);
      expect(body.preferred).toBeNull();
    });
  });

  test("omits allowed_routes when saving a policy that never supplied it", async () => {
    const policy = {
      success: true,
      data: {
        policy: {
          mode: "selected",
          allowed_providers: ["ollama"],
          preferred: { provider: "ollama", model: "llama3.1:8b" },
          source: "db",
          managed_by_env: false,
          revision: "rev-1",
          error: null,
          scope: "installation",
        },
      },
    };
    (global.fetch as jest.Mock) = jest.fn((url: string) => {
      if (String(url).includes("/ai/provider-policy")) {
        return Promise.resolve({ ok: true, json: async () => policy });
      }
      if (String(url).includes("/ai/providers")) {
        return Promise.resolve({ ok: true, json: async () => WRAPPED });
      }
      return Promise.resolve({ ok: true, json: async () => ({ api_key: "sat" }) });
    });

    renderSettings();

    await screen.findByLabelText(/Use only this model/i);
    fireEvent.click(screen.getByRole("button", { name: /Save Routing Policy/i }));

    await waitFor(() => {
      const put = (global.fetch as jest.Mock).mock.calls.find(
        ([url, init]: [string, any]) =>
          String(url).includes("/ai/provider-policy") && init?.method === "PUT"
      );
      expect(put).toBeTruthy();
      const body = JSON.parse(put[1].body);
      expect(body).not.toHaveProperty("allowed_routes");
    });
  });

  test("shows authentication failure, not a generic working badge", async () => {
    const checked = {
      ...WRAPPED,
      data: {
        ...WRAPPED.data,
        providers: WRAPPED.data.providers.map((p: any) => p.provider.id === "openai"
          ? {
              ...p,
              usage: {
                last_check_at: "2026-10-24T12:00:00Z",
                last_check_ok: false,
                last_check_status: "authentication_failed",
                last_check_message: "The provider rejected the saved credential.",
              },
            }
          : p),
      },
    };
    (global.fetch as jest.Mock) = jest.fn((url: string) => {
      if (String(url).includes("/ai/provider-policy")) {
        return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
      }
      if (String(url).includes("/ai/providers")) {
        return Promise.resolve({ ok: true, json: async () => checked });
      }
      return Promise.resolve({ ok: true, json: async () => ({ api_key: "sat" }) });
    });

    renderSettings();

    expect(
      await screen.findByText("Authentication failed")
    ).toBeInTheDocument();
    expect(
      screen.getByText("The provider rejected the saved credential.")
    ).toBeInTheDocument();
    expect(screen.queryByText("✓ Working")).not.toBeInTheDocument();
  });

  test("shows an actionable hint when an Ollama check is explicitly unavailable", async () => {
    setupFetch({
      providers: providersWith(
        ollamaProvider(explicitCheck("unavailable"))
      ),
    });

    renderSettings();

    const hint = await screen.findByText(/Check that Ollama is running/i);
    expect(hint).toHaveTextContent(
      /model storage is connected and readable/i
    );
    expect(hint).toHaveTextContent(
      /Test Connection again or choose an approved provider/i
    );
  });

  test.each([
    [
      "another provider",
      providersWith(openAIProvider(explicitCheck("unavailable"))),
    ],
    [
      "a different failed Ollama status",
      providersWith(ollamaProvider(explicitCheck("authentication_failed"))),
    ],
    [
      "a usage-limit Ollama status",
      providersWith(ollamaProvider(explicitCheck("usage_limit"))),
    ],
    [
      "a successful Ollama check",
      providersWith(ollamaProvider(explicitCheck("ready", true))),
    ],
    [
      "an Ollama card before any check",
      providersWith(ollamaProvider()),
    ],
  ])("does not show the Ollama hint for %s", async (_label, providers) => {
    setupFetch({ providers });
    renderSettings();

    await screen.findByText("Where Atom may send requests");
    expect(
      screen.queryByText(/Check that Ollama is running/i)
    ).not.toBeInTheDocument();
  });

  test("failed policy save restores the prior effective controls", async () => {
    const policy = {
      success: true,
      data: {
        policy: {
          mode: "selected",
          allowed_providers: ["ollama"],
          preferred: null,
          source: "db",
          managed_by_env: false,
          revision: "rev-1",
          error: null,
          scope: "installation",
        },
      },
    };
    (global.fetch as jest.Mock) = jest.fn((url: string, init?: any) => {
      if (String(url).includes("/ai/provider-policy")) {
        if (init?.method === "PUT") {
          return Promise.resolve({
            ok: false,
            status: 400,
            json: async () => ({ detail: "Preferred provider must be in the allowed set." }),
          });
        }
        return Promise.resolve({ ok: true, json: async () => policy });
      }
      if (String(url).includes("/ai/providers")) {
        return Promise.resolve({ ok: true, json: async () => WRAPPED });
      }
      return Promise.resolve({ ok: true, json: async () => ({ api_key: "sat" }) });
    });

    renderSettings();
    await screen.findByText("Where Atom may send requests");
    fireEvent.click(screen.getByLabelText(/Automatic among enabled providers/i));
    fireEvent.click(screen.getByRole("button", { name: /Save Routing Policy/i }));

    await screen.findByText(/Preferred provider must be in the allowed set/i);
    expect(screen.getByLabelText(/Only selected providers/i)).toBeChecked();
    expect(screen.getByLabelText(/Automatic among enabled providers/i)).not.toBeChecked();
  });

  test("a stale check cannot show Ready after the key is gone", async () => {
    const noKey = {
      ...WRAPPED,
      data: {
        ...WRAPPED.data,
        providers: WRAPPED.data.providers.map((p: any) => p.provider.id === "openai"
          ? {
              ...p,
              has_api_keys: false,
              status: "inactive",
              usage: {
                last_check_at: "2026-10-24T12:00:00Z",
                last_check_ok: true,
                last_check_status: "ready",
                last_check_message: "Provider answered.",
              },
            }
          : p),
      },
    };
    (global.fetch as jest.Mock) = jest.fn((url: string) => {
      if (String(url).includes("/ai/provider-policy")) {
        return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
      }
      if (String(url).includes("/ai/providers")) {
        return Promise.resolve({ ok: true, json: async () => noKey });
      }
      return Promise.resolve({ ok: true, json: async () => ({ api_key: "sat" }) });
    });

    renderSettings();
    await screen.findByRole("heading", { name: "OpenAI" });
    expect(screen.getAllByText("Not configured").length).toBeGreaterThan(0);
    expect(screen.queryByText(/Ready — checked/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Connection checked/i)).not.toBeInTheDocument();
  });

  test("shows Connection checked for a healthy saved credential", async () => {
    const checked = {
      ...WRAPPED,
      data: {
        ...WRAPPED.data,
        providers: WRAPPED.data.providers.map((p: any) =>
          p.provider.id === "openai"
            ? {
                ...p,
                usage: {
                  last_check_at: "2026-10-24T12:00:00Z",
                  last_check_ok: true,
                  last_check_status: "ready",
                  last_check_message: "Provider answered.",
                },
              }
            : p
        ),
      },
    };
    setupFetch({ providers: checked });

    renderSettings();

    expect(
      await screen.findByText(/Connection checked/i)
    ).toBeInTheDocument();
    expect(screen.queryByText(/Ready — checked/i)).not.toBeInTheDocument();
  });

  test("warns when an explicit check confirms the matching configured model is unavailable", async () => {
    setupFetch({
      providers: providersWith(openAIProvider({
        last_check_at: "2026-10-24T12:00:00Z",
        last_check_ok: true,
        last_check_status: "ready",
        last_check_message: "Provider answered.",
        last_check_model: "gpt-5.3",
        last_check_configured_model_available: false,
      })),
    });

    renderSettings();

    expect(
      await screen.findByText("Configured model unavailable")
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Update the model or provider/i)
    ).toHaveTextContent(/recheck/i);
    expect(
      screen.getByText(/Testing another model does not change/i)
    ).toBeInTheDocument();
  });

  test.each([
    [
      "availability is unknown",
      { last_check_configured_model_available: null },
    ],
    [
      "availability is still available",
      { last_check_configured_model_available: true },
    ],
    ["the checked model differs", { last_check_model: "gpt-4.1" }],
    ["the checked model is empty", { last_check_model: "" }],
    [
      "the explicit check failed",
      {
        last_check_ok: false,
        last_check_status: "authentication_failed",
      },
    ],
  ])("does not warn when %s", async (_label, usageOverrides) => {
    setupFetch({
      providers: providersWith(openAIProvider({
        last_check_at: "2026-10-24T12:00:00Z",
        last_check_ok: true,
        last_check_status: "ready",
        last_check_message: "Provider answered.",
        last_check_model: "gpt-5.3",
        last_check_configured_model_available: false,
        ...usageOverrides,
      })),
    });

    renderSettings();

    await screen.findByText("Where Atom may send requests");
    expect(
      screen.queryByText("Configured model unavailable")
    ).not.toBeInTheDocument();
  });

  test("does not warn when configured availability is omitted or the key is gone", async () => {
    const staleUsage: Record<string, any> = {
      last_check_at: "2026-10-24T12:00:00Z",
      last_check_ok: true,
      last_check_status: "ready",
      last_check_message: "Provider answered.",
      last_check_model: "gpt-5.3",
    };
    setupFetch({
      providers: providersWith({
        ...openAIProvider(staleUsage),
        has_api_keys: false,
        status: "inactive",
      }),
    });

    renderSettings();

    await screen.findByRole("heading", { name: "OpenAI" });
    expect(
      screen.queryByText("Configured model unavailable")
    ).not.toBeInTheDocument();
  });

  test("environment-managed policy disables conflicting controls", async () => {
    const managed = {
      success: true,
      data: {
        policy: {
          mode: "selected",
          allowed_providers: ["ollama"],
          preferred: null,
          source: "env",
          managed_by_env: true,
          revision: "rev-env",
          error: null,
          scope: "installation",
        },
      },
    };
    (global.fetch as jest.Mock) = jest.fn((url: string) => {
      if (String(url).includes("/ai/provider-policy")) {
        return Promise.resolve({ ok: true, json: async () => managed });
      }
      if (String(url).includes("/ai/providers")) {
        return Promise.resolve({ ok: true, json: async () => WRAPPED });
      }
      return Promise.resolve({ ok: true, json: async () => ({ api_key: "sat" }) });
    });

    renderSettings();

    expect(
      await screen.findByText(/Managed by this installation/i)
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Save Routing Policy/i })
    ).toBeDisabled();
    expect(screen.getByLabelText(/Only selected providers/i)).toBeDisabled();
  });

  test("requires an explicit Run sample check before requesting a sample", async () => {
    const fetchMock = setupFetch();

    renderSettings();
    const { select, run } = await revealSampleChoices();

    const testCall = callsTo(fetchMock, "/test")[0];
    expect(String(testCall[0])).toMatch(
      /\/api\/ai\/providers\/openai\/test\/?$/
    );
    expect(testCall[1]?.method).toBe("POST");
    expect(within(select).getByRole("option", { name: "alpha" })).toBeInTheDocument();
    expect(within(select).getByRole("option", { name: "beta" })).toBeInTheDocument();
    // A normally available configured model still gets the default-model
    // disclaimer, and it is rendered only once.
    expect(
      screen.getAllByText(/Testing another model does not change your default model/i)
    ).toHaveLength(1);

    await chooseWhenReady(select, "alpha");
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);

    await clickWhenReady(run);
    await expectTitle("Sample passed");
    expect(
      screen.getByText(/correct one fact, then try a new request/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/expect the model to ask rather than guess/i)
    ).toBeInTheDocument();
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(1);

    const details = screen
      .getByText("Try a task before delegating")
      .closest("details");
    expect(details).not.toHaveAttribute("open");

    const fetchCallsBefore = fetchMock.mock.calls.length;
    fireEvent.click(screen.getByText("Try a task before delegating"));
    expect(details).toHaveAttribute("open");

    const practiceTask = screen.getByLabelText("Practice task") as HTMLSelectElement;
    expect(practiceTask.tagName).toBe("SELECT");
    expect(practiceTask.value).toBe("");
    expect(
      screen.getByRole("option", { name: "Choose a practice task" })
    ).toBeInTheDocument();
    const prepareQuote = screen.getByRole("option", {
      name: "Prepare a quote",
    }) as HTMLOptionElement;
    const planSeating = screen.getByRole("option", {
      name: "Plan seating",
    }) as HTMLOptionElement;
    fireEvent.change(practiceTask, { target: { value: prepareQuote.value } });
    expect(practiceTask.value).toBe(prepareQuote.value);
    fireEvent.change(practiceTask, { target: { value: planSeating.value } });
    expect(practiceTask.value).toBe(planSeating.value);

    expect(fetchMock.mock.calls).toHaveLength(fetchCallsBefore);
  });

  test("requires an explicit sample when the configured model is unconfirmed", async () => {
    const fetchMock = setupFetch({
      test: providerTestResult({
        configured_model_available: null,
        sample_models: ["alpha", "beta"],
      }),
    });

    renderSettings();
    const card = await findProviderCard();
    await clickWhenReady(testButton(card));

    expect(
      await screen.findByText(/provider did not confirm your configured model/i)
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Configured model not available")
    ).not.toBeInTheDocument();

    const select = await screen.findByLabelText("Sample model for openai");
    const run = screen.getByRole("button", { name: "Run sample check" });
    expect(select).toHaveValue("");
    expect(run).toBeDisabled();
    expect(
      within(select).getByRole("option", { name: /Select a model to test/i })
    ).toBeInTheDocument();
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);

    await chooseWhenReady(select, "alpha");
    await waitFor(() => expect(run).toBeEnabled());
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);
  });

  test("requires an explicit alternative when the configured model is unavailable", async () => {
    const fetchMock = setupFetch({
      test: providerTestResult({
        configured_model_available: false,
        sample_models: ["alpha", "beta"],
      }),
    });

    renderSettings();
    const card = await findProviderCard();
    await clickWhenReady(testButton(card));

    const select = await screen.findByLabelText("Sample model for openai");
    const run = screen.getByRole("button", { name: "Run sample check" });
    expect(select).toHaveValue("");
    expect(run).toBeDisabled();
    expect(
      within(select).getByRole("option", { name: /Select a model to test/i })
    ).toBeInTheDocument();
    expect(
      within(select).getByRole("option", { name: "alpha" })
    ).toBeInTheDocument();
    expect(
      within(select).getByRole("option", { name: "beta" })
    ).toBeInTheDocument();
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);

    await chooseWhenReady(select, "alpha");
    await waitFor(() => expect(run).toBeEnabled());
    await clickWhenReady(run);
    await expectTitle("Sample passed");
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(1);
  });

  test("keeps the connection toast honest when the configured model is unavailable", async () => {
    setupFetch({
      test: providerTestResult({ configured_model_available: false }),
    });

    renderSettings();
    const card = await findProviderCard();
    await clickWhenReady(testButton(card));

    await waitFor(() => expect(mockToast).toHaveBeenCalled());
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
      title: "Connection checked",
      description: expect.stringMatching(/Configured model unavailable/i),
    }));
  });

  test("reports a connected provider without running a sample when the catalogue sample is empty", async () => {
    const fetchMock = setupFetch({
      test: providerTestResult({
        model_count: 7,
        sample_models: [],
        configured_model_available: null,
      }),
    });

    renderSettings();
    const card = await findProviderCard();
    await clickWhenReady(testButton(card));

    await waitFor(() => expect(mockToast).toHaveBeenCalled());
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
      title: "Connection checked",
      description: "Provider connected. Choose a chat model that supports structured text and check again before running the sample.",
    }));
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);
  });

  test("posts the selected model to starter-check with auth and JSON", async () => {
    const fetchMock = setupFetch();

    renderSettings();
    const { select, run } = await revealSampleChoices();
    await chooseWhenReady(select, "alpha");
    await clickWhenReady(run);

    await waitFor(() => {
      expect(callsTo(fetchMock, "/starter-check")).toHaveLength(1);
    });
    const [url, init] = callsTo(fetchMock, "/starter-check")[0];
    expect(String(url)).toMatch(
      /\/api\/ai\/providers\/openai\/starter-check\/?$/
    );
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({
      model_id: "alpha",
      confirm: true,
    });
    expect(init.headers.Authorization).toBe("Bearer jwt-123");
    expect(
      init.headers["Content-Type"] ?? init.headers["content-type"]
    ).toContain("application/json");
  });

  test.each([
    ["a pass for the exact provider and model", {}, "Sample passed"],
    [
      "a mismatch when the routed provider differs",
      { provider: "openrouter" },
      "Sample routed elsewhere",
    ],
    [
      "a mismatch when the routed model differs",
      { model: "beta" },
      "Sample routed elsewhere",
    ],
  ])("reports %s", async (_label, identity, title) => {
    const expectedTitle = title as string;
    setupFetch({ sample: sampleResult(identity as Record<string, any>) });

    renderSettings();
    const { select, run } = await revealSampleChoices();
    await chooseWhenReady(select, "alpha");
    await clickWhenReady(run);

    await expectTitle(expectedTitle);
    for (const other of [
      "Sample passed",
      "Sample routed elsewhere",
      "Sample did not pass",
    ]) {
      if (other !== expectedTitle) expectNoTitle(other);
    }
  });

  test("reports a wrong answer as a failed sample", async () => {
    setupFetch({
      sample: sampleResult({ passed: false, status: "wrong_answer" }),
    });

    renderSettings();
    const { select, run } = await revealSampleChoices();
    await chooseWhenReady(select, "alpha");
    await clickWhenReady(run);

    await expectTitle("Sample did not pass");
    expectNoTitle("Sample passed");
    expectNoTitle("Sample routed elsewhere");
    expect(
      screen.queryByText("Try a task before delegating")
    ).not.toBeInTheDocument();
  });

  test("offers the ranked alternate after a wrong_answer without running or saving it", async () => {
    const fetchMock = setupFetch({
      test: providerTestResult({
        model: null,
        sample_models: ["alpha", "beta", "gamma"],
        starter_suggestion: "alpha",
        starter_alternative: "beta",
      }),
      sample: sampleResult({
        passed: false,
        status: "wrong_answer",
        model: "alpha",
      }),
    });

    renderSettings();
    const { select, run } = await revealSampleChoices();
    expect(select).toHaveValue("alpha");
    await clickWhenReady(run);

    await expectTitle("Sample did not pass");
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(1);
    const recovery = await screen.findByRole("button", {
      name: "Select beta for the next sample",
    });
    expect(recovery).toHaveAttribute("type", "button");
    expect(
      screen.getByText(/same provider.*ranked for planning/i)
    ).toHaveTextContent(/does not run the sample/i);

    const callsBeforeSelecting = fetchMock.mock.calls.length;
    fireEvent.click(recovery);

    await waitFor(() => expectNoTitle("Sample did not pass"));
    expect(select).toHaveValue("beta");
    expect(
      screen.queryByRole("button", {
        name: "Select beta for the next sample",
      })
    ).not.toBeInTheDocument();
    expect(fetchMock.mock.calls).toHaveLength(callsBeforeSelecting);
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(1);
    expect(
      fetchMock.mock.calls.some(
        ([url, init]: [string, any]) =>
          /\/keys\/?/.test(String(url)) && init?.method === "POST"
      )
    ).toBe(false);
  });

  test("clears the prior sample result when the selected model changes", async () => {
    const fetchMock = setupFetch();

    renderSettings();
    const { select, run } = await revealSampleChoices();
    await chooseWhenReady(select, "alpha");
    await clickWhenReady(run);
    await expectTitle("Sample passed");

    await chooseWhenReady(select, "beta");

    await waitFor(() => expectNoTitle("Sample passed"));
    expectNoTitle("Sample routed elsewhere");
    expectNoTitle("Sample did not pass");
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(1);
  });

  test.each([
    [
      "a failed test request",
      { testResponse: { ok: false, status: 500, json: async () => ({}) } },
    ],
    [
      "an unsuccessful test payload",
      { test: { success: false, data: {} } },
    ],
    ["a test result marked not ok", { test: providerTestResult({ ok: false }) }],
    [
      "a missing sample catalogue",
      {
        test: providerTestResult({
          sample_models: null,
          configured_model_available: false,
        }),
      },
    ],
    [
      "an empty sample catalogue",
      {
        test: providerTestResult({
          sample_models: [],
          configured_model_available: false,
        }),
      },
    ],
    [
      "a malformed sample catalogue",
      { test: providerTestResult({ sample_models: "alpha" }) },
    ],
  ])("renders no sample choices for %s", async (_label, options) => {
    setupFetch(options as FetchSetup);

    renderSettings();
    const card = await findProviderCard();
    await clickWhenReady(testButton(card));
    await settle();

    expect(
      screen.queryByLabelText("Sample model for openai")
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Run sample check" })
    ).not.toBeInTheDocument();
  });

  test("offers the confirmed configured model when the sample catalogue is omitted", async () => {
    const test = providerTestResult();
    delete (test.data as Record<string, any>).sample_models;
    setupFetch({ test });

    renderSettings();
    const { select } = await revealSampleChoices();

    const option = within(select).getByRole("option", { name: /gpt-5\.3/ });
    expect(option).toBeInTheDocument();
    expect(option).not.toBeDisabled();
    await chooseWhenReady(select, (option as HTMLOptionElement).value);
    expect(select).toHaveValue((option as HTMLOptionElement).value);
  });

  test("does not offer an ineligible configured model and requires an eligible choice", async () => {
    const test = providerTestResult({
      model: "text-embedding-3-small",
      model_count: 2,
      sample_models: ["text-embedding-3-small", "gpt-5.3"],
      configured_model_available: true,
      configured_model_sample_eligible: false,
    });
    setupFetch({ test });

    renderSettings();
    const { select } = await revealSampleChoices();

    const values = Array.from(select.querySelectorAll("option")).map(
      (option) => (option as HTMLOptionElement).value
    );
    expect(values).toContain("gpt-5.3");
    expect(values).not.toContain("text-embedding-3-small");
    expect(select).toHaveValue("");
  });

  test("preselects a sixth starter suggestion without inference and clears the note on override", async () => {
    const fetchMock = setupFetch({
      test: providerTestResult({
        model: null,
        sample_models: ["m1", "m2", "m3", "m4", "m5"],
        starter_suggestion: "m6",
      }),
    });

    renderSettings();
    const { select } = await revealSampleChoices();

    const values = Array.from(select.querySelectorAll("option")).map(
      (option) => (option as HTMLOptionElement).value
    );
    expect(values).toEqual(["m1", "m2", "m3", "m4", "m5", "m6"]);
    expect(select).toHaveValue("m6");
    const note = screen.getByText(
      /Suggested for planning based on model scores/i
    );
    expect(note).toHaveTextContent(
      "Suggested for planning based on model scores. Run the sample, then review a practice task before using real data."
    );
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);

    await chooseWhenReady(select, "m2");
    expect(select).toHaveValue("m2");
    await waitFor(() =>
      expect(
        screen.queryByText(/Suggested for planning based on model scores/i)
      ).not.toBeInTheDocument()
    );
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);
  });

  test("keeps valid options but requires a manual choice when starter selection is required", async () => {
    const fetchMock = setupFetch({
      test: providerTestResult({
        model: null,
        sample_models: ["m1", "m2", "m3"],
        starter_suggestion: "m4",
        starter_selection_required: true,
      }),
    });

    renderSettings();
    const { select, run } = await revealSampleChoices();

    expect(
      screen.getByText(/No model is recommended for this provider/i)
    ).toHaveTextContent(
      "No model is recommended for this provider. Choose a model manually, then run the sample."
    );
    const values = Array.from(select.querySelectorAll("option")).map(
      (option) => (option as HTMLOptionElement).value
    );
    expect(values).toEqual(["", "m1", "m2", "m3"]);
    expect(select).toHaveValue("");
    expect(run).toBeDisabled();
    expect(
      screen.queryByText(/Suggested for planning based on model scores/i)
    ).not.toBeInTheDocument();
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);

    await chooseWhenReady(select, "m2");
    expect(select).toHaveValue("m2");
    expect(run).toBeEnabled();
    expect(
      screen.queryByText(/No model is recommended for this provider/i)
    ).not.toBeInTheDocument();
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);
  });

  test("keeps the confirmed configured model ahead of required manual starter selection", async () => {
    const fetchMock = setupFetch({
      test: providerTestResult({
        sample_models: ["m1", "m2"],
        starter_selection_required: true,
      }),
    });

    renderSettings();
    const { select, run } = await revealSampleChoices();

    const values = Array.from(select.querySelectorAll("option")).map(
      (option) => (option as HTMLOptionElement).value
    );
    expect(values).toEqual(["m1", "m2", "gpt-5.3"]);
    expect(select).toHaveValue("gpt-5.3");
    expect(run).toBeEnabled();
    expect(
      screen.queryByText(/No model is recommended for this provider/i)
    ).not.toBeInTheDocument();
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);
  });

  test("keeps the confirmed configured model ahead of a backend starter suggestion", async () => {
    const fetchMock = setupFetch({
      test: providerTestResult({
        sample_models: ["m1", "m2", "m3", "m4", "m5"],
        starter_suggestion: "m6",
      }),
    });

    renderSettings();
    const { select } = await revealSampleChoices();

    const values = Array.from(select.querySelectorAll("option")).map(
      (option) => (option as HTMLOptionElement).value
    );
    expect(values).toEqual(["m1", "m2", "m3", "m4", "m5", "gpt-5.3"]);
    expect(values).not.toContain("m6");
    expect(select).toHaveValue("gpt-5.3");
    expect(
      screen.queryByText(/Suggested for planning based on model scores/i)
    ).not.toBeInTheDocument();
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);
  });

  test("explains when the configured model cannot run the text sample", async () => {
    const test = providerTestResult({
      model: "text-embedding-3-small",
      model_count: 1,
      sample_models: ["text-embedding-3-small"],
      configured_model_available: true,
      configured_model_sample_eligible: false,
    });
    const fetchMock = setupFetch({ test });

    renderSettings();
    const card = await findProviderCard();
    await clickWhenReady(testButton(card));

    await waitFor(() => expect(mockToast).toHaveBeenCalled());
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({
      title: "Connection checked",
      description: "Provider connected. Choose a chat model that supports structured text and check again before running the sample.",
    }));
    expect(callsTo(fetchMock, "/starter-check")).toHaveLength(0);
    expect(
      screen.queryByLabelText("Sample model for openai")
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Run sample check" })
    ).not.toBeInTheDocument();
  });

  test("clears the prior sample result when the API key is updated", async () => {
    setupFetch();

    renderSettings();
    const { select, run } = await revealSampleChoices();
    await chooseWhenReady(select, "alpha");
    await clickWhenReady(run);
    await expectTitle("Sample passed");

    const card = select.closest(".provider-card") as HTMLElement;
    const update = within(card).getByRole("button", { name: "Update Key" });
    await clickWhenReady(update);

    expectNoTitle("Sample passed");
    expectNoTitle("Sample routed elsewhere");
    expectNoTitle("Sample did not pass");
    expect(
      screen.queryByLabelText("Sample model for openai")
    ).not.toBeInTheDocument();
  });

  test('shows the OpenCode notes on their matching provider cards', async () => {
    (global.fetch as jest.Mock) = jest.fn((url: string) =>
      Promise.resolve({
        ok: true,
        json: async () =>
          String(url).includes('/ai/providers')
            ? { success: true, data: {
                providers: [['opencode-go', 'OpenCode Go'], ['opencode', 'OpenCode'], ['openai', 'OpenAI']].map(([id, name]) => ({
                  provider: { id, name, description: '', base_url: null, supported_tasks: ['coding'], model: 'default' },
                  has_api_keys: false, status: 'inactive', usage: {},
                })),
                total_providers: 3,
              } }
            : { api_key: 'sat' },
      })
    );

    renderSettings();
    await screen.findByRole('heading', { name: 'OpenCode Go' });

    const goCard = screen.getByText("OpenCode Go").closest(".provider-card")!;
    const opencodeCard = screen.getByText("OpenCode").closest(".provider-card")!;

    expect(goCard.textContent).toMatch(/Go is designed for coding agents/i);
    expect(goCard.textContent).not.toMatch(/billed separately from Go/i);
    expect(opencodeCard.textContent).toMatch(/billed separately from Go/i);
    expect(opencodeCard.textContent).not.toMatch(/Go is designed for coding agents/i);
  });

  test("uses the actual provider ID only for duplicate names in headings, policy options, preferred list, and key labels", async () => {
    setupFetch({
      providers: providersWith(
        catalogProvider({
          id: "acme-us",
          name: "Acme",
          model: "acme-fast",
          tasks: ["reasoning"],
          hasKeys: true,
        }),
        catalogProvider({
          id: "acme-eu",
          name: "Acme",
          model: "acme-eu-model",
          hasKeys: true,
        }),
        catalogProvider({
          id: "solo",
          name: "Solo",
          model: "solo-1",
          tasks: ["vision"],
          hasKeys: true,
        }),
      ),
      policy: selectedPolicy(["acme-us", "acme-eu", "solo"]),
    });

    renderSettings();

    await screen.findByRole("heading", { name: "Acme (acme-us)" });
    expect(
      screen.getByRole("heading", { name: "Acme (acme-eu)" })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Solo", exact: true })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Acme", exact: true })
    ).not.toBeInTheDocument();

    const policySection = screen
      .getByText("Where Atom may send requests")
      .closest(".provider-policy-section") as HTMLElement;
    expect(
      await within(policySection).findByLabelText("Acme (acme-us)")
    ).toBeInTheDocument();
    expect(
      within(policySection).getByLabelText("Acme (acme-eu)")
    ).toBeInTheDocument();
    expect(within(policySection).getByLabelText("Solo")).toBeInTheDocument();
    expect(
      within(policySection).queryByLabelText("Acme", { exact: true })
    ).not.toBeInTheDocument();

    const preferred = screen.getByLabelText(
      /Preferred provider/i
    ) as HTMLSelectElement;
    expect(
      within(preferred)
        .getAllByRole("option")
        .map((option) => option.textContent)
    ).toEqual([
      "No preferred provider",
      "Acme (acme-us)",
      "Acme (acme-eu)",
      "Solo",
    ]);

    const keyCases = [
      ["Acme (acme-us)", "Enter API key"],
      ["Acme (acme-eu)", "Enter API key"],
      ["Solo", "Enter API key"],
    ] as const;
    for (const [label, placeholder] of keyCases) {
      const card = screen
        .getByRole("heading", { name: label })
        .closest(".provider-card") as HTMLElement;
      fireEvent.click(within(card).getByRole("button", { name: "Update Key" }));
      const input = within(card).getByLabelText(`API key for ${label}`);
      expect(input).toHaveAttribute("type", "password");
      expect(input).toHaveAttribute("placeholder", placeholder);
      expect(input).toHaveValue("");
    }
  });

  test("filters category cards by name, id, and model while preserving totals, policy, order, and a draft key", async () => {
    const fetchMock = setupFetch({
      providers: providersWith(
        catalogProvider({
          id: "acme-us",
          name: "Acme",
          model: "acme-fast",
        }),
        catalogProvider({
          id: "acme-eu",
          name: "Acme",
          model: "acme-eu-model",
          hasKeys: true,
        }),
        catalogProvider({
          id: "solo",
          name: "Solo",
          model: "solo-1",
          hasKeys: true,
        }),
      ),
      policy: selectedPolicy(["acme-eu", "solo"]),
    });

    renderSettings();

    const search = await screen.findByRole("searchbox", {
      name: /Filter providers by name, ID, or model/i,
    });
    expect(search).toHaveAttribute("type", "search");
    expect(search).toHaveAttribute("placeholder", "Name, ID, or model");

    const statusSection = document.getElementById(
      "provider-status"
    ) as HTMLElement;
    const policySection = screen
      .getByText("Where Atom may send requests")
      .closest(".provider-policy-section") as HTMLElement;
    await within(policySection).findByLabelText("Acme (acme-eu)");
    await screen.findByRole("heading", { name: "Acme (acme-us)" });
    await settle();

    const statValues = () =>
      Array.from(statusSection.querySelectorAll(".stat-number")).map(
        (node) => node.textContent
      );
    const cardHeadings = () =>
      Array.from(
        document.querySelectorAll("#provider-categories .provider-card h3")
      ).map((node) => node.textContent);
    const preferredLabels = () =>
      Array.from(
        (screen.getByLabelText(/Preferred provider/i) as HTMLSelectElement)
          .options
      ).map((option) => option.textContent);

    expect(
      within(statusSection).getByText(/Showing 3 of 3 providers/)
    ).toBeInTheDocument();
    expect(statValues()).toEqual(["2", "0", "3"]);
    expect(cardHeadings()).toEqual([
      "Acme (acme-us)",
      "Acme (acme-eu)",
      "Solo",
    ]);
    expect(preferredLabels()).toEqual([
      "No preferred provider",
      "Acme (acme-eu)",
      "Solo",
    ]);

    const usCard = screen
      .getByRole("heading", { name: "Acme (acme-us)" })
      .closest(".provider-card") as HTMLElement;
    const draftKeyInput = within(usCard).getByLabelText(
      "API key for Acme (acme-us)"
    );
    fireEvent.change(draftKeyInput, {
      target: { value: "sk-live-secret-123" },
    });
    expect(draftKeyInput).toHaveValue("sk-live-secret-123");

    const fetchCallsBeforeFiltering = fetchMock.mock.calls.length;

    fireEvent.change(search, { target: { value: "ACME" } });
    expect(
      within(statusSection).getByText(/Showing 2 of 3 providers/)
    ).toBeInTheDocument();
    expect(cardHeadings()).toEqual(["Acme (acme-us)", "Acme (acme-eu)"]);
    expect(statValues()).toEqual(["2", "0", "3"]);

    fireEvent.change(search, { target: { value: "solo" } });
    expect(
      within(statusSection).getByText(/Showing 1 of 3 providers/)
    ).toBeInTheDocument();
    expect(cardHeadings()).toEqual(["Solo"]);
    expect(
      within(policySection).getByLabelText("Acme (acme-eu)")
    ).toBeChecked();
    expect(within(policySection).getByLabelText("Solo")).toBeChecked();
    expect(preferredLabels()).toEqual([
      "No preferred provider",
      "Acme (acme-eu)",
      "Solo",
    ]);
    expect(statValues()).toEqual(["2", "0", "3"]);

    fireEvent.change(search, { target: { value: "acme-us" } });
    expect(
      within(statusSection).getByText(/Showing 1 of 3 providers/)
    ).toBeInTheDocument();
    expect(cardHeadings()).toEqual(["Acme (acme-us)"]);

    fireEvent.change(search, { target: { value: "ACME-FAST" } });
    expect(
      within(statusSection).getByText(/Showing 1 of 3 providers/)
    ).toBeInTheDocument();
    expect(cardHeadings()).toEqual(["Acme (acme-us)"]);

    fireEvent.change(search, {
      target: { value: "sk-live-secret-123" },
    });
    expect(
      within(statusSection).getByText(/Showing 0 of 3 providers/)
    ).toBeInTheDocument();
    expect(cardHeadings()).toEqual([]);
    expect(screen.getByText(/No providers match/i)).toHaveTextContent(
      "sk-live-secret-123"
    );
    expect(
      screen.getByText(/credentials are never searched/i)
    ).toBeInTheDocument();
    expect(statValues()).toEqual(["2", "0", "3"]);

    fireEvent.click(screen.getByRole("button", { name: /clear/i }));
    expect(search).toHaveValue("");
    expect(document.activeElement).toBe(search);
    expect(
      within(statusSection).getByText(/Showing 3 of 3 providers/)
    ).toBeInTheDocument();
    expect(cardHeadings()).toEqual([
      "Acme (acme-us)",
      "Acme (acme-eu)",
      "Solo",
    ]);
    expect(screen.queryByText(/No providers match/i)).not.toBeInTheDocument();
    expect(
      screen.getByLabelText("API key for Acme (acme-us)")
    ).toHaveValue("sk-live-secret-123");
    expect(statValues()).toEqual(["2", "0", "3"]);
    expect(
      within(policySection).getByLabelText("Acme (acme-eu)")
    ).toBeChecked();
    expect(fetchMock.mock.calls).toHaveLength(fetchCallsBeforeFiltering);
  });

  test("keeps sample selection and result when filtering hides and restores the provider card", async () => {
    setupFetch();

    renderSettings();
    const { select, run } = await revealSampleChoices();
    await chooseWhenReady(select, "alpha");
    await clickWhenReady(run);
    await expectTitle("Sample passed");

    const search = screen.getByRole("searchbox", {
      name: /Filter providers by name, ID, or model/i,
    });
    fireEvent.change(search, { target: { value: "openrouter" } });

    expect(
      screen.getByRole("heading", { name: "OpenRouter", exact: true })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "OpenAI", exact: true })
    ).not.toBeInTheDocument();
    expect(screen.queryAllByText("Sample passed")).toHaveLength(0);
    expect(
      screen.getByText(/Showing 1 of 2 providers/)
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /clear/i }));

    expect(
      screen.getByRole("heading", { name: "OpenAI", exact: true })
    ).toBeInTheDocument();
    expect(screen.getAllByText("Sample passed").length).toBeGreaterThan(0);
    expect(screen.getByLabelText("Sample model for openai")).toHaveValue(
      "alpha"
    );
  });
});
