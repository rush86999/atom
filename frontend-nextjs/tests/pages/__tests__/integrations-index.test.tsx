import React from "react";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import IntegrationsPage from "@/pages/integrations/index";

// File-local router mock with mutable query/isReady so deep-link tests can
// simulate landing on /integrations?connect=gmail.
jest.mock("next/router", () => {
  const state: { query: Record<string, any>; isReady: boolean } = {
    query: {},
    isReady: true,
  };
  const router = {
    get query() {
      return state.query;
    },
    get isReady() {
      return state.isReady;
    },
    push: jest.fn(),
    replace: jest.fn(),
    prefetch: jest.fn(),
    back: jest.fn(),
    reload: jest.fn(),
    pathname: "/integrations",
    asPath: "/integrations",
    events: { on: jest.fn(), off: jest.fn(), emit: jest.fn() },
  };
  return {
    __esModule: true,
    __routerState: state,
    useRouter: () => router,
  };
});

const { __routerState } = jest.requireMock("next/router") as any;

const okResponse = (body: any) => ({
  ok: true,
  status: 200,
  json: async () => body,
});
const errResponse = (status: number) => ({
  ok: false,
  status,
  json: async () => ({}),
});

const navigationErrors: string[] = [];
const vc: any = (window as any)._virtualConsole;
if (vc && vc.on) {
  vc.on("jsdomError", (error: any) => {
    const message = String(error && (error.message || error));
    if (message.includes("Not implemented: navigation")) {
      navigationErrors.push(message);
    }
  });
}

describe("IntegrationsPage", () => {
  const mockFetch = jest.fn();

  beforeEach(() => {
    jest.clearAllMocks();
    global.fetch = mockFetch;
  });

  /**
   * The hub only probes integrations that have a health-endpoint mapping;
   * unmapped cards render as "Connect" by design (round 80). Assert the
   * summary dynamically so catalog growth doesn't break the suite.
   */
  async function expectSummary(): Promise<{ connected: number; total: number }> {
    // wait past the initial "0 of 0" pre-health render
    await waitFor(() => {
      const el = screen.getByText(/\d+ of \d+ Connected/);
      const m = el.textContent!.match(/(\d+) of (\d+)/)!;
      expect(Number(m[2])).toBeGreaterThan(0);
    });
    const el = screen.getByText(/\d+ of \d+ Connected/);
    const match = el.textContent!.match(/(\d+) of (\d+)/)!;
    return { connected: Number(match[1]), total: Number(match[2]) };
  }

  it("shows connected cards from connection-status, healthy when probed ok", async () => {
    const CONNECTED = ["slack", "github", "notion"];
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/connection-status")) {
        return Promise.resolve(
          okResponse({
            providers: Object.fromEntries(
              CONNECTED.map((id) => [id, { connected: true, source: "user_connection" }]),
            ),
          }),
        );
      }
      return Promise.resolve(okResponse({}));
    });

    render(<IntegrationsPage />);
    expect(
      screen.getByRole("heading", { name: /ATOM Integrations Hub/i }),
    ).toBeInTheDocument();

    const { connected, total } = await expectSummary();
    expect(total).toBeGreaterThanOrEqual(30); // catalog keeps growing
    expect(connected).toBe(CONNECTED.length);

    const healthyPct = Math.round((connected / total) * 100);
    expect(screen.getByText(`${healthyPct}%`)).toBeInTheDocument();
    expect(screen.getByText("Healthy").previousSibling?.textContent).toBe(
      String(connected),
    );
    // every connected card shows Manage; the rest show Connect
    expect(screen.getAllByText("Manage").length).toBe(connected);
    expect(screen.getAllByText("Connected").length).toBeGreaterThan(0);
  });

  it("shows amber authorization badges instead of Connected/healthy for expired OAuth grants even when health returns 200", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/connection-status")) {
        return Promise.resolve(
          okResponse({
            providers: {
              // Longer-lived valid grant: stays green Connected.
              slack: {
                connected: true,
                source: "oauth_token",
                authorization_status: undefined,
              },
              outlook: {
                connected: true,
                source: "oauth_token",
                authorization_status: "refresh_needed",
              },
              github: {
                connected: true,
                source: "oauth_token",
                authorization_status: "reconnect_needed",
              },
            },
          }),
        );
      }
      if (url.includes("/ingestion-status")) {
        return Promise.resolve(okResponse({ apps: {} }));
      }
      // Every health endpoint responds HTTP 200, including the expired grants.
      return Promise.resolve(okResponse({ ok: true }));
    });

    render(<IntegrationsPage />);
    const { connected } = await expectSummary();
    // connected/source semantics are preserved for consumers/counts.
    expect(connected).toBe(3);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Refresh Status/i })).toBeEnabled();
    });

    const slackCard = document.getElementById("integration-slack")!;
    const outlookCard = document.getElementById("integration-outlook")!;
    const githubCard = document.getElementById("integration-github")!;

    expect(within(slackCard).getByText("Connected")).toBeInTheDocument();
    expect(within(slackCard).getByText("Manage")).toBeInTheDocument();

    expect(within(outlookCard).queryByText("Connected")).toBeNull();
    const refreshBadge = within(outlookCard).getByRole("status", {
      name: /Refresh needed/i,
    });
    expect(refreshBadge).toHaveTextContent("Refresh needed");
    expect(refreshBadge.className).toContain("amber");
    expect(within(outlookCard).getByText("Manage")).toBeInTheDocument();

    expect(within(githubCard).queryByText("Connected")).toBeNull();
    const reconnectBadge = within(githubCard).getByRole("status", {
      name: /Reconnect needed/i,
    });
    expect(reconnectBadge).toHaveTextContent("Reconnect needed");
    expect(reconnectBadge.className).toContain("amber");
    expect(within(githubCard).getByText("Manage")).toBeInTheDocument();

    // Only the longer-lived grant counts as healthy despite all 200s.
    expect(screen.getByText("Healthy").previousSibling?.textContent).toBe("1");
    expect(screen.getByText("Warnings").previousSibling?.textContent).toBe("2");
    expect(screen.getAllByText("Manage").length).toBe(3);
  });

  it("marks every integration unknown when all status sources fail", async () => {
    mockFetch.mockImplementation(() => Promise.resolve(errResponse(503)));

    render(<IntegrationsPage />);
    const { total } = await expectSummary();
    await waitFor(() => {
      expect(screen.getByText(`0 of ${total} Connected`)).toBeInTheDocument();
    });
    expect(screen.getByText("0%")).toBeInTheDocument();
    // no connection + no health probe => "unknown", never "error"
    expect(screen.getByText("Errors").previousSibling?.textContent).toBe("0");
    expect(screen.getByText("Unknown").previousSibling?.textContent).toBe(
      String(total),
    );
    expect(screen.getAllByText("Connect").length).toBe(total);
  });

  it("reads connection-status and probes only the connected integration", async () => {
    mockFetch.mockImplementation((url: string) =>
      url.includes("/connection-status")
        ? Promise.resolve(
            okResponse({
              providers: {
                salesforce: { connected: true, source: "user_connection" },
              },
            }),
          )
        : url.includes("/health")
          ? Promise.resolve(okResponse({}))
          : Promise.resolve(errResponse(404)),
    );

    render(<IntegrationsPage />);
    const { connected } = await expectSummary();
    expect(connected).toBe(1);

    expect(mockFetch.mock.calls).toContainEqual([
      "/api/integrations/connection-status",
      expect.objectContaining({ headers: expect.any(Object) }),
    ]);

    const healthCalls = mockFetch.mock.calls.filter(([url]: [string]) =>
      String(url).includes("/health"),
    );
    // Only the connected provider is probed; unconnected ones are skipped.
    expect(healthCalls).toEqual([
      [
        "/api/integrations/salesforce/health",
        expect.objectContaining({ headers: expect.any(Object) }),
      ],
    ]);
  });

  it("skips health probes for disconnected integrations but probes connected ones", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/connection-status")) {
        return Promise.resolve(
          okResponse({
            providers: {
              slack: { connected: true, source: "user_connection" },
              whatsapp: { connected: false, source: "env" },
            },
          }),
        );
      }
      if (url.includes("/ingestion-status")) {
        return Promise.resolve(okResponse({ apps: {} }));
      }
      if (url.includes("/health") || url.includes("/status")) {
        return Promise.resolve(okResponse({}));
      }
      return Promise.resolve(errResponse(404));
    });

    render(<IntegrationsPage />);
    const { connected } = await expectSummary();
    expect(connected).toBe(1);

    const probed = mockFetch.mock.calls
      .map(([url]: [string]) => String(url))
      .filter((url) => url.includes("/health"));

    // Connected provider is still probed...
    expect(probed).toContain("/api/integrations/slack/health");
    // ...but the disconnected one is never probed (no 503 from its health).
    expect(probed).not.toContain("/api/whatsapp/health");
    expect(probed).toEqual(["/api/integrations/slack/health"]);
  });

  it("filters the grid by category", async () => {
    mockFetch.mockImplementation(() => Promise.resolve(errResponse(503)));
    render(<IntegrationsPage />);
    await waitFor(() => {
      expect(screen.getByText("0%")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /CRM/i }));
    expect(screen.getByText("Salesforce")).toBeInTheDocument();
    expect(screen.getByText("HubSpot")).toBeInTheDocument();
    expect(screen.queryByText("Slack")).not.toBeInTheDocument();
    expect(screen.queryByText("Stripe")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /File Storage/i }));
    expect(screen.getByText("Box")).toBeInTheDocument();
    expect(screen.getByText("Dropbox")).toBeInTheDocument();
    expect(screen.queryByText("Salesforce")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /All Integrations/i }));
    expect(screen.getByText("Slack")).toBeInTheDocument();
    expect(screen.getByText("Stripe")).toBeInTheDocument();
  });

  it("navigates to the integration detail page when a card is clicked", async () => {
    navigationErrors.length = 0;
    mockFetch.mockImplementation(() => Promise.resolve(errResponse(503)));
    render(<IntegrationsPage />);
    await waitFor(() => {
      expect(screen.getByText("0%")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Salesforce"));
    expect(navigationErrors).toHaveLength(1);

    navigationErrors.length = 0;
    fireEvent.click(screen.getByText("Gmail"));
    expect(navigationErrors).toHaveLength(1);
  });

  it("re-fetches health on Refresh Status click", async () => {
    mockFetch.mockImplementation(() => Promise.resolve(errResponse(503)));
    render(<IntegrationsPage />);
    const { total } = await expectSummary();
    await waitFor(() => {
      expect(screen.getByText(`0 of ${total} Connected`)).toBeInTheDocument();
    });

    const callsAfterMount = mockFetch.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: /Refresh Status/i }));
    await waitFor(() => {
      expect(mockFetch.mock.calls.length).toBeGreaterThan(callsAfterMount);
    });
  });

  it("deep-links ?connect=<provider> to a highlighted card", async () => {
    __routerState.query = { connect: "gmail" };
    mockFetch.mockImplementation(() => Promise.resolve(okResponse({})));

    render(<IntegrationsPage />);
    await screen.findByRole("heading", { name: /ATOM Integrations Hub/i });

    await waitFor(() => {
      const el = document.getElementById("integration-gmail");
      expect(el).not.toBeNull();
      expect(el!.className).toContain("ring-2");
    });
  });

  it("clears unknown ?connect targets without crashing", async () => {
    __routerState.query = { connect: "nonexistent-provider" };
    mockFetch.mockImplementation(() => Promise.resolve(okResponse({})));

    render(<IntegrationsPage />);
    await screen.findByRole("heading", { name: /ATOM Integrations Hub/i });
    await waitFor(() => {
      expect(screen.getByText(/\d+ of \d+ Connected/)).toBeInTheDocument();
    });
  });
});
