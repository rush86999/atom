import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { ChakraProvider, defaultSystem } from "@chakra-ui/react";
import RoutingDashboardPage from "@/pages/settings/routing";
import { apiClient } from "@/lib/api-client";
import { useUserRole } from "@/lib/user-role";

// Chakra v3 recipes clone their default recipe objects with structuredClone
// during render. The jest jsdom sandbox does not expose the Node global, so
// provide a JSON-based fallback (recipes are plain serializable objects).
if (typeof globalThis.structuredClone !== "function") {
  (globalThis as any).structuredClone = (value: unknown) => {
    if (typeof value !== "object" || value === null) return value;
    return JSON.parse(JSON.stringify(value));
  };
}

jest.mock("@/lib/api-client", () => ({
  apiClient: { get: jest.fn() },
}));

jest.mock("@/lib/user-role", () => ({
  useUserRole: jest.fn(),
}));

jest.mock("@/components/layout/Layout", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));

const mockGet = apiClient.get as jest.Mock;
const mockUseUserRole = useUserRole as jest.Mock;

const ADMIN_ROLE = {
  role: "workspace_admin",
  userId: "user-admin",
  level: 5,
  isSupervisor: true,
  isAdmin: true,
  loading: false,
};

const MEMBER_ROLE = {
  role: "member",
  userId: "user-member",
  level: 3,
  isSupervisor: false,
  isAdmin: false,
  loading: false,
};

const PENDING_ROLE = {
  role: null,
  userId: null,
  level: 0,
  isSupervisor: false,
  isAdmin: false,
  loading: true,
};

const UNKNOWN_ROLE = {
  role: null,
  userId: null,
  level: 0,
  isSupervisor: false,
  isAdmin: false,
  loading: false,
};

const ENABLED_RESPONSE = {
  data: {
    enabled: true,
    ema_enabled: true,
    stats: {
      feedback_samples: 5123,
      model_success_rates: {
        "gpt-4o": 0.9,
        "claude-3.5": 0.55,
        "deepseek-v3": 0.2,
      },
      ema_scores: {
        "llama3:8b": { score: 0.4, success_rate: 0.5, avg_latency_ms: 300, avg_cost: 0.0001, samples: 50 },
        "gpt-4o": { score: 0.82, success_rate: 0.9, avg_latency_ms: 1200, avg_cost: 0.01, samples: 100 },
      },
    },
  },
};

const renderWithChakra = (ui: React.ReactElement) =>
  render(<ChakraProvider value={defaultSystem}>{ui}</ChakraProvider>);

describe("RoutingDashboardPage", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockGet.mockResolvedValue(ENABLED_RESPONSE);
    mockUseUserRole.mockReturnValue(ADMIN_ROLE);
  });

  it("waits for the current identity before fetching stats", () => {
    mockUseUserRole.mockReturnValue(PENDING_ROLE);

    renderWithChakra(<RoutingDashboardPage />);

    expect(screen.getByText(/checking your workspace permissions/i)).toBeInTheDocument();
    expect(screen.queryByText("Learning Router is off")).not.toBeInTheDocument();
    expect(mockGet).not.toHaveBeenCalled();
  });

  it("does not fetch admin-only stats for an ordinary member", async () => {
    mockUseUserRole.mockReturnValue(MEMBER_ROLE);

    renderWithChakra(<RoutingDashboardPage />);

    expect(await screen.findByText(/available to workspace admins and above/i)).toBeInTheDocument();
    expect(screen.queryByText("Learning Router is off")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /settings/i })).toHaveAttribute("href", "/settings");
    expect(mockGet).not.toHaveBeenCalled();
  });

  it("keeps an unknown identity distinct from a confirmed insufficient role", () => {
    mockUseUserRole.mockReturnValue(UNKNOWN_ROLE);

    renderWithChakra(<RoutingDashboardPage />);

    expect(screen.getByText(/couldn't verify your workspace role/i)).toBeInTheDocument();
    expect(screen.queryByText(/your current role does not have access/i)).not.toBeInTheDocument();
    expect(screen.queryByText("Learning Router is off")).not.toBeInTheDocument();
    expect(mockGet).not.toHaveBeenCalled();
  });

  it("treats a cached admin role without a verified user id as unknown", () => {
    mockUseUserRole.mockReturnValue({ ...ADMIN_ROLE, userId: null });

    renderWithChakra(<RoutingDashboardPage />);

    expect(screen.getByText(/couldn't verify your workspace role/i)).toBeInTheDocument();
    expect(screen.queryByText(/your current role does not have access/i)).not.toBeInTheDocument();
    expect(screen.queryByText("Learning Router is off")).not.toBeInTheDocument();
    expect(mockGet).not.toHaveBeenCalled();
  });

  it("shows the loading skeleton while admin stats are pending", () => {
    mockGet.mockReturnValue(new Promise(() => {}));

    const { container } = renderWithChakra(<RoutingDashboardPage />);

    expect(container.querySelectorAll(".animate-pulse").length).toBe(3);
    expect(screen.queryByText("Learning Router is off")).not.toBeInTheDocument();
  });

  it("renders the disabled banner when routing is off", async () => {
    mockGet.mockResolvedValue({
      data: {
        enabled: false,
        ema_enabled: false,
        stats: { feedback_samples: 0, model_success_rates: {}, ema_scores: {} },
      },
    });

    renderWithChakra(<RoutingDashboardPage />);

    await waitFor(() => {
      expect(screen.getByText("Learning Router is off")).toBeInTheDocument();
    });
    expect(screen.getByText("ATOM_LEARNING_ROUTER=true")).toBeInTheDocument();
    expect(screen.getByText("ATOM_EMA_ROUTER_ENABLED=true")).toBeInTheDocument();
    // ML Predictor Status card shows Off
    expect(screen.getByText("ATOM_LEARNING_ROUTER=false")).toBeInTheDocument();
  });

  it("renders stat cards, EMA table and per-model success rates", async () => {
    renderWithChakra(<RoutingDashboardPage />);

    await waitFor(() => {
      expect(screen.getByText("5,123")).toBeInTheDocument();
    });
    expect(mockGet).toHaveBeenCalledWith("/api/chat/routing-stats");

    // Stat cards
    expect(screen.getByText("Feedback Samples")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument(); // Models Tracked (success rates)
    expect(screen.getByText("Active")).toBeInTheDocument(); // ML Predictor Status
    expect(screen.getByText("Blended")).toBeInTheDocument(); // EMA Telemetry

    // EMA table — sorted by score desc: gpt-4o (0.82) before llama3:8b (0.4)
    const rows = screen.getAllByRole("row");
    expect(rows[1]).toHaveTextContent("gpt-4o");
    expect(rows[1]).toHaveTextContent("82.0%");
    expect(rows[1]).toHaveTextContent("90%");
    expect(rows[1]).toHaveTextContent("1200 ms");
    expect(rows[1]).toHaveTextContent("$0.0100");
    expect(rows[1]).toHaveTextContent("100");
    expect(rows[2]).toHaveTextContent("llama3:8b");
    expect(rows[2]).toHaveTextContent("40.0%");

    // Per-model success rates with tiered badges ("90%" also appears in the
    // EMA table row for gpt-4o, so scope by the EMA row or use the all-query)
    expect(screen.getAllByText("90%").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("55%")).toBeInTheDocument();
    expect(screen.getByText("20%")).toBeInTheDocument();
  });

  it("shows the no-data message when there are no per-model stats", async () => {
    mockGet.mockResolvedValue({
      data: {
        enabled: true,
        ema_enabled: false,
        stats: { feedback_samples: 0, model_success_rates: {}, ema_scores: {} },
      },
    });

    renderWithChakra(<RoutingDashboardPage />);

    await waitFor(() => {
      expect(
        screen.getByText(/no per-model data yet/i)
      ).toBeInTheDocument();
    });
    // EMA table hidden when empty
    expect(screen.queryByText("EMA Protocol Telemetry (Real-Time)")).not.toBeInTheDocument();
    // EMA Telemetry card: collected but not blended
    expect(screen.getByText("Collected")).toBeInTheDocument();
  });

  it("refreshes stats when the refresh button is clicked", async () => {
    renderWithChakra(<RoutingDashboardPage />);
    await waitFor(() => expect(screen.getByText("5,123")).toBeInTheDocument());

    const callsAfterMount = mockGet.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));

    await waitFor(() => {
      expect(mockGet.mock.calls.length).toBeGreaterThan(callsAfterMount);
    });
  });

  it("shows a retry instead of the disabled banner when stats retrieval fails", async () => {
    mockGet
      .mockRejectedValueOnce(new Error("boom"))
      .mockResolvedValueOnce(ENABLED_RESPONSE);

    renderWithChakra(<RoutingDashboardPage />);

    await waitFor(() => {
      expect(screen.getByText("Couldn't load routing telemetry")).toBeInTheDocument();
    });
    expect(screen.queryByText("Learning Router is off")).not.toBeInTheDocument();
    expect(screen.queryByText("ATOM_LEARNING_ROUTER=false")).not.toBeInTheDocument();
    expect(mockGet).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /retry/i }));

    await waitFor(() => {
      expect(screen.getByText("5,123")).toBeInTheDocument();
    });
    expect(mockGet).toHaveBeenCalledTimes(2);
  });

  it("treats an HTTP 200 stats error as unavailable and keeps the last good telemetry", async () => {
    const STATS_ERROR_RESPONSE = {
      data: {
        enabled: false,
        ema_enabled: false,
        stats: { error: "stats backend exploded: secret detail" },
      },
    };
    mockGet
      .mockResolvedValueOnce(STATS_ERROR_RESPONSE)
      .mockResolvedValueOnce(ENABLED_RESPONSE)
      .mockResolvedValueOnce(STATS_ERROR_RESPONSE);

    renderWithChakra(<RoutingDashboardPage />);

    await waitFor(() => {
      expect(screen.getByText("Couldn't load routing telemetry")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
    expect(screen.queryByText("Learning Router is off")).not.toBeInTheDocument();
    expect(screen.queryByText("ATOM_LEARNING_ROUTER=false")).not.toBeInTheDocument();
    expect(screen.queryByText(/no per-model data yet/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/stats backend exploded/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /retry/i }));

    await waitFor(() => expect(screen.getByText("5,123")).toBeInTheDocument());
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /refresh/i })).not.toBeDisabled();
    });

    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));

    await waitFor(() => {
      expect(screen.getByText("Couldn't load routing telemetry")).toBeInTheDocument();
    });
    // Keep the last known good metrics rather than replacing them with zeros.
    expect(screen.getByText("5,123")).toBeInTheDocument();
    expect(screen.queryByText("Learning Router is off")).not.toBeInTheDocument();
    expect(screen.queryByText(/stats backend exploded/i)).not.toBeInTheDocument();
  });
});
