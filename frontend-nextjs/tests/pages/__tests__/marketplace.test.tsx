import React from "react";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import MarketplacePage from "@/pages/marketplace";
import { toast } from "react-hot-toast";

jest.mock("react-hot-toast", () => ({
  toast: {
    success: jest.fn(),
    error: jest.fn(),
  },
}));

const mockPush = jest.fn();
jest.mock("next/router", () => ({
  useRouter: () => ({ push: mockPush, query: {}, pathname: "/marketplace" }),
}));

const mockUseSession = jest.fn();
jest.mock("next-auth/react", () => ({
  useSession: () => mockUseSession(),
}));

const okResponse = (body: any) => ({
  ok: true,
  status: 200,
  json: async () => body,
});
const errResponse = (status: number, body?: any) => ({
  ok: false,
  status,
  json: async () => body || {},
  text: async () => JSON.stringify(body || {}),
});

const importOperationId = (url: string): string => {
  const match = String(url).match(/[?&]operation_id=([^&]+)/);
  return match ? decodeURIComponent(match[1]) : "";
};

const storedImportOperations = (): Array<string | null> => {
  const values: Array<string | null> = [];
  for (let i = 0; i < sessionStorage.length; i += 1) {
    const key = sessionStorage.key(i);
    values.push(key ? sessionStorage.getItem(key) : null);
  }
  return values;
};

const verifiedImportReceipt = (
  operationId: string,
  verificationStatus: "verified" | "already_applied" = "verified",
) => {
  const canonical = `workflow-template:import:${operationId}`;
  return {
    status: "success",
    workflow_id: "workflow_abc123",
    editor_url: "/workflows/editor/workflow_abc123",
    operation_id: canonical,
    audit_id: canonical,
    verification: {
      status: verificationStatus,
      effect: "committed",
      audit_id: canonical,
    },
  };
};

const TEMPLATES = [
  {
    template_id: "tpl-1",
    name: "Lead Enrichment",
    description: "Enrich leads with public data",
    category: "data_processing",
    author: "atom",
    version: "1.2.0",
    tags: ["salesforce", "hubspot"],
    usage_count: 342,
    rating: 4.5,
    created_at: "2026-01-10T00:00:00Z",
    complexity: "medium",
    can_import: true,
    steps: [
      { name: "Fetch lead", service: "salesforce", action: "query" },
      { name: "Enrich", service: "clearbit", action: "enrich" },
    ],
    input_schema: { lead_id: { type: "string" }, limit: { type: "number" } },
  },
  {
    template_id: "tpl-2",
    name: "Daily Report",
    description: "Send a daily summary report",
    category: "reporting",
    author: "atom",
    version: "0.9.0",
    tags: ["slack"],
    usage_count: 12,
    rating: 0,
    created_at: "2026-02-01T00:00:00Z",
    complexity: "low",
    can_import: true,
    steps: [],
    input_schema: {},
  },
];

describe("MarketplacePage", () => {
  const mockFetch = jest.fn();

  beforeEach(() => {
    jest.clearAllMocks();
    sessionStorage.clear();
    localStorage.clear();
    mockUseSession.mockReturnValue({
      data: {
        user: {
          id: "user-1",
          email: "user@example.com",
          tenant_id: "tenant-1",
          workspace_id: "workspace-1",
        },
      },
      status: "authenticated",
    });
    global.fetch = mockFetch;
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/import")) {
        return Promise.resolve(
          okResponse(verifiedImportReceipt(importOperationId(url))),
        );
      }
      return Promise.resolve(okResponse(TEMPLATES));
    });
  });

  it("shows skeleton cards while templates are loading", () => {
    mockFetch.mockImplementation(() => new Promise(() => {}));
    const { container } = render(<MarketplacePage />);
    expect(
      screen.getByRole("heading", { name: /Workflow Marketplace/i }),
    ).toBeInTheDocument();
    expect(container.querySelectorAll(".animate-pulse").length).toBe(3);
  });

  it("renders template cards with mapped metadata", async () => {
    render(<MarketplacePage />);
    expect(await screen.findByText("Lead Enrichment")).toBeInTheDocument();
    expect(screen.getByText("Enrich leads with public data")).toBeInTheDocument();

    expect(screen.getAllByText("Data Processing").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Reporting").length).toBeGreaterThan(0);
    expect(screen.getByText("salesforce")).toBeInTheDocument();
    expect(screen.getByText("hubspot")).toBeInTheDocument();
    expect(screen.getByText("4.5")).toBeInTheDocument();
    expect(screen.getByText("342")).toBeInTheDocument();
    expect(screen.getByText("Daily Report")).toBeInTheDocument();
    expect(screen.getByText("0.0")).toBeInTheDocument();
  });

  it("shows the error banner when fetching templates fails", async () => {
    mockFetch.mockImplementation(() => Promise.resolve(errResponse(500)));
    render(<MarketplacePage />);
    await waitFor(() => {
      expect(
        screen.getByText(
          "Could not load workflow templates. Make sure the backend is running on port 8000, then refresh.",
        ),
      ).toBeInTheDocument();
    });
  });

  it("shows the empty state and clears filters", async () => {
    mockFetch.mockImplementation((url: string) =>
      url.includes("category=automation")
        ? Promise.resolve(okResponse([]))
        : Promise.resolve(okResponse(TEMPLATES)),
    );
    render(<MarketplacePage />);
    await screen.findByText("Lead Enrichment");

    fireEvent.click(screen.getByRole("button", { name: /Automation/i }));
    await waitFor(() => {
      expect(
        screen.getByText("No workflows found matching your criteria."),
      ).toBeInTheDocument();
    });
    expect(mockFetch).toHaveBeenCalledWith(
      "/api/workflow-templates?category=automation",
      expect.objectContaining({ headers: {} }),
    );

    fireEvent.click(screen.getByRole("button", { name: /Clear filters/i }));
    await waitFor(() => {
      expect(screen.getByText("Lead Enrichment")).toBeInTheDocument();
    });
    const plainCalls = mockFetch.mock.calls.filter(
      ([url]: [string]) => url === "/api/workflow-templates",
    );
    expect(plainCalls.length).toBeGreaterThanOrEqual(2);
  });

  it("filters templates client-side by search query", async () => {
    render(<MarketplacePage />);
    await screen.findByText("Lead Enrichment");

    fireEvent.change(
      screen.getByPlaceholderText("Search workflows..."),
      { target: { value: "daily" } },
    );
    expect(screen.getByText("Daily Report")).toBeInTheDocument();
    expect(screen.queryByText("Lead Enrichment")).not.toBeInTheDocument();

    fireEvent.change(
      screen.getByPlaceholderText("Search workflows..."),
      { target: { value: "zzz" } },
    );
    expect(
      screen.getByText("No workflows found matching your criteria."),
    ).toBeInTheDocument();
  });

  it("re-fetches with the selected category and renders category results", async () => {
    mockFetch.mockImplementation((url: string) =>
      url.includes("category=ai_ml")
        ? Promise.resolve(
            okResponse([
              {
                template_id: "tpl-ml",
                name: "ML Pipeline",
                description: "Train and evaluate a model",
                category: "ai_ml",
                author: "atom",
                version: "1.0.0",
                tags: ["python"],
                usage_count: 7,
                rating: 4.0,
                created_at: "2026-03-01T00:00:00Z",
                complexity: "high",
                can_import: true,
                steps: [],
                input_schema: {},
              },
            ]),
          )
        : Promise.resolve(okResponse(TEMPLATES)),
    );
    render(<MarketplacePage />);
    await screen.findByText("Lead Enrichment");

    fireEvent.click(screen.getByRole("button", { name: /AI\/ML/i }));
    await waitFor(() => {
      expect(screen.getByText("ML Pipeline")).toBeInTheDocument();
    });
    expect(mockFetch).toHaveBeenCalledWith(
      "/api/workflow-templates?category=ai_ml",
      expect.objectContaining({ headers: {} }),
    );
    expect(screen.queryByText("Lead Enrichment")).not.toBeInTheDocument();
  });

  it("imports a template with an operation id and shows audit-backed success", async () => {
    render(<MarketplacePage />);
    await screen.findByText("Lead Enrichment");

    fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);
    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        expect.stringMatching(
          /^\/api\/workflow-templates\/tpl-1\/import\?operation_id=/,
        ),
        expect.objectContaining({ method: "POST" }),
      );
      expect(toast.success).toHaveBeenCalledWith(
        expect.stringContaining(
          "Workflow imported — opening the editor… (audit: workflow-template:import:",
        ),
      );
    });
    expect(mockPush).toHaveBeenCalledWith(
      "/workflows/editor/workflow_abc123",
    );
  });

  it("shows an error toast when the import fails", async () => {
    mockFetch.mockImplementation((url: string) =>
      url.includes("/import")
        ? Promise.resolve(errResponse(403, { detail: "Not authorized" }))
        : Promise.resolve(okResponse(TEMPLATES)),
    );
    render(<MarketplacePage />);
    await screen.findByText("Lead Enrichment");

    fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);
    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith(
        "Import failed: Not authorized",
      );
    });
    expect(mockPush).not.toHaveBeenCalled();
  });

  it("shows one unresolved feedback element when the import request throws", async () => {
    mockFetch.mockImplementation((url: string) =>
      url.includes("/import")
        ? Promise.reject(new Error("network down"))
        : Promise.resolve(okResponse(TEMPLATES)),
    );
    render(<MarketplacePage />);
    await screen.findByText("Lead Enrichment");

    fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);
    await waitFor(() => {
      expect(screen.getAllByRole("status")).toHaveLength(1);
      expect(screen.getByRole("status")).toHaveTextContent(
        "Failed to connect to server — retry to confirm the same import.",
      );
      expect(screen.getByRole("status")).toHaveTextContent("Import reference:");
    });
    expect(toast.error).not.toHaveBeenCalled();
  });

  describe("import permission feedback", () => {
    const deniedTemplates = TEMPLATES.map((template) => ({
      ...template,
      can_import: false,
    }));

    it("keeps templates browsable and previewable while disabling grid import", async () => {
      mockFetch.mockImplementation(() =>
        Promise.resolve(okResponse(deniedTemplates)),
      );
      render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");

      const previewButtons = screen.getAllByRole("button", {
        name: /Preview/i,
      });
      expect(previewButtons[0]).toBeEnabled();

      const importButtons = screen.getAllByRole("button", {
        name: /^Import$/i,
      });
      importButtons.forEach((button) => expect(button).toBeDisabled());
      expect(
        screen.getAllByText(
          "You don't have permission to import workflows.",
        ).length,
      ).toBeGreaterThan(0);

      fireEvent.click(importButtons[0]);
      expect(mockFetch).not.toHaveBeenCalledWith(
        expect.stringContaining("/import"),
        expect.anything(),
      );
    });

    it("keeps preview content visible and disables import inside the dialog", async () => {
      mockFetch.mockImplementation(() =>
        Promise.resolve(okResponse(deniedTemplates)),
      );
      render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");

      fireEvent.click(
        screen.getAllByRole("button", { name: /Preview/i })[0],
      );
      const dialog = await screen.findByRole("dialog");
      expect(within(dialog).getByText("Lead Enrichment")).toBeInTheDocument();
      expect(within(dialog).getByText("Fetch lead")).toBeInTheDocument();
      expect(
        within(dialog).getByRole("button", { name: /Import Workflow/i }),
      ).toBeDisabled();
      expect(
        within(dialog).getByText(
          "You don't have permission to import workflows.",
        ),
      ).toBeInTheDocument();

      fireEvent.click(
        within(dialog).getByRole("button", { name: /Import Workflow/i }),
      );
      expect(mockFetch).not.toHaveBeenCalledWith(
        expect.stringContaining("/import"),
        expect.anything(),
      );
    });

    it("enables import only for templates explicitly marked importable", async () => {
      mockFetch.mockImplementation(() =>
        Promise.resolve(
          okResponse([
            { ...TEMPLATES[0], can_import: true },
            { ...TEMPLATES[1], can_import: false },
          ]),
        ),
      );
      render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");

      const importButtons = screen.getAllByRole("button", {
        name: /^Import$/i,
      });
      expect(importButtons[0]).toBeEnabled();
      expect(importButtons[1]).toBeDisabled();
    });

    it("defaults to denying import when can_import is missing or malformed", async () => {
      mockFetch.mockImplementation(() =>
        Promise.resolve(
          okResponse([
            { ...TEMPLATES[0], can_import: undefined },
            { ...TEMPLATES[1], can_import: "true" },
          ]),
        ),
      );
      render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");

      screen
        .getAllByRole("button", { name: /^Import$/i })
        .forEach((button) => expect(button).toBeDisabled());
    });
  });

  it("previews a template with steps and inputs, then imports from the dialog", async () => {
    render(<MarketplacePage />);
    await screen.findByText("Lead Enrichment");

    fireEvent.click(screen.getAllByRole("button", { name: /Preview/i })[0]);

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Lead Enrichment")).toBeInTheDocument();
    expect(within(dialog).getByText("medium")).toBeInTheDocument();
    expect(within(dialog).getByText("Fetch lead")).toBeInTheDocument();
    expect(within(dialog).getByText("Enrich")).toBeInTheDocument();
    expect(within(dialog).getByText("lead_id")).toBeInTheDocument();
    expect(within(dialog).getByText("limit")).toBeInTheDocument();

    fireEvent.click(
      within(dialog).getByRole("button", { name: /Import Workflow/i }),
    );
    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        expect.stringMatching(
          /^\/api\/workflow-templates\/tpl-1\/import\?operation_id=/,
        ),
        expect.objectContaining({ method: "POST" }),
      );
      expect(toast.success).toHaveBeenCalledWith(
        expect.stringContaining("Workflow imported — opening the editor…"),
      );
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("toggles between grid and list view", async () => {
    render(<MarketplacePage />);
    await screen.findByText("Lead Enrichment");

    const toggleButtons = screen
      .getAllByRole("button")
      .filter(
        (button) =>
          !!button.querySelector('svg[class*="lucide-layout-grid"]') ||
          !!button.querySelector('svg[class*="lucide-list"]'),
      );
    expect(toggleButtons).toHaveLength(2);

    const [gridToggle, listToggle] = toggleButtons;
    expect(gridToggle.className).toContain("bg-secondary");
    expect(listToggle.className).not.toContain("bg-secondary");

    fireEvent.click(listToggle);

    await waitFor(() => {
      expect(listToggle.className).toContain("bg-secondary");
      expect(gridToggle.className).not.toContain("bg-secondary");
    });

    fireEvent.click(gridToggle);
    await waitFor(() => {
      expect(gridToggle.className).toContain("bg-secondary");
      expect(listToggle.className).not.toContain("bg-secondary");
    });
  });

  describe("personal starter readiness", () => {
    const PERSONAL_TEMPLATES = [
      {
        template_id: "template_personal_invoice_chase",
        name: "Personal: Invoice Chase (Freelancer)",
        description: "Chase unpaid invoices with approval gates",
        category: "business",
        author: "Atom",
        version: "1.0.0",
        tags: ["gmail"],
        usage_count: 0,
        rating: 0,
        complexity: "beginner",
        can_import: true,
        steps: [],
        input_schema: {},
      },
    ];

    it("shows a Connect CTA when an integration is missing", async () => {
      mockFetch.mockImplementation((url: string) => {
        if (url.includes("/readiness")) {
          return Promise.resolve(
            okResponse({
              success: true,
              ready: false,
              connected: [],
              missing: ["gmail"],
              connect_urls: ["/settings/integrations?connect=gmail"],
            }),
          );
        }
        return Promise.resolve(okResponse(PERSONAL_TEMPLATES));
      });

      render(<MarketplacePage />);
      expect(
        await screen.findByText("Personal: Invoice Chase (Freelancer)"),
      ).toBeInTheDocument();

      const cta = await screen.findByText(
        "Setup needed: connect gmail",
      );
      expect(cta.closest("a")).toHaveAttribute(
        "href",
        "/settings/integrations?connect=gmail",
      );
    });

    it("shows no setup badge when readiness reports ready", async () => {
      mockFetch.mockImplementation((url: string) => {
        if (url.includes("/readiness")) {
          return Promise.resolve(
            okResponse({
              success: true,
              ready: true,
              connected: ["gmail"],
              missing: [],
              connect_urls: [],
            }),
          );
        }
        return Promise.resolve(okResponse(PERSONAL_TEMPLATES));
      });

      render(<MarketplacePage />);
      await screen.findByText("Personal: Invoice Chase (Freelancer)");
      await waitFor(() => {
        expect(screen.queryByText(/Setup needed/i)).not.toBeInTheDocument();
      });
    });
  });

  describe("post-import handoff", () => {
    it("navigates to the editor for a verified matching receipt", async () => {
      mockFetch.mockImplementation((url: string) => {
        if (url.includes("/import")) {
          return Promise.resolve(
            okResponse(verifiedImportReceipt(importOperationId(url))),
          );
        }
        return Promise.resolve(okResponse(TEMPLATES));
      });

      render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");

      fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);
      await waitFor(() => {
        const importCall = mockFetch.mock.calls.find(([url]) =>
          String(url).includes("/import"),
        );
        const canonical = `workflow-template:import:${importOperationId(
          importCall[0],
        )}`;
        expect(mockPush).toHaveBeenCalledWith(
          "/workflows/editor/workflow_abc123",
        );
        expect(toast.success).toHaveBeenCalledWith(
          expect.stringContaining(`audit: ${canonical}`),
        );
      });
      expect(Object.keys(sessionStorage)).toHaveLength(0);
    });

    it("reuses the persisted operation id after a lost response and reload", async () => {
      let importAttempts = 0;
      mockFetch.mockImplementation((url: string) => {
        if (url.includes("/import")) {
          importAttempts += 1;
          const operationId = importOperationId(url);
          if (importAttempts === 1) {
            return Promise.reject(new Error("network down"));
          }
          return Promise.resolve(
            okResponse(verifiedImportReceipt(operationId, "already_applied")),
          );
        }
        return Promise.resolve(okResponse(TEMPLATES));
      });

      const firstRender = render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");
      fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);
      expect(await screen.findByRole("status")).toHaveTextContent(
        "Failed to connect to server — retry to confirm the same import.",
      );

      const firstImportCall = mockFetch.mock.calls.find(([url]) =>
        String(url).includes("/import"),
      );
      const operationId = importOperationId(firstImportCall[0]);
      expect(operationId).not.toBe("");
      expect(storedImportOperations()).toEqual([operationId]);

      firstRender.unmount();
      render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");
      fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);

      await waitFor(() => {
        expect(mockPush).toHaveBeenCalledWith(
          "/workflows/editor/workflow_abc123",
        );
      });
      const importCalls = mockFetch.mock.calls.filter(([url]) =>
        String(url).includes("/import"),
      );
      expect(importCalls).toHaveLength(2);
      expect(importOperationId(importCalls[1][0])).toBe(operationId);
      expect(toast.success).toHaveBeenCalledWith(
        expect.stringContaining("audit: workflow-template:import:"),
      );
      expect(storedImportOperations()).not.toContain(operationId);
    });

    it("retains the same operation id after a 503 unknown result", async () => {
      let importAttempts = 0;
      mockFetch.mockImplementation((url: string) => {
        if (url.includes("/import")) {
          importAttempts += 1;
          const operationId = importOperationId(url);
          const canonical = `workflow-template:import:${operationId}`;
          if (importAttempts === 1) {
            return Promise.resolve(
              errResponse(503, {
                operation_id: canonical,
                audit_id: canonical,
              }),
            );
          }
          return Promise.resolve(
            okResponse(verifiedImportReceipt(operationId)),
          );
        }
        return Promise.resolve(okResponse(TEMPLATES));
      });

      render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");
      fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);
      await waitFor(() => {
        expect(screen.getByRole("status")).toHaveTextContent(
          "Import status unknown — retry to confirm the same operation.",
        );
      });

      const firstImportCall = mockFetch.mock.calls.find(([url]) =>
        String(url).includes("/import"),
      );
      const operationId = importOperationId(firstImportCall[0]);
      const canonical = `workflow-template:import:${operationId}`;
      expect(screen.getByRole("status")).toHaveTextContent(
        `Import reference: ${canonical}`,
      );
      expect(storedImportOperations()).toContain(operationId);

      await waitFor(() => {
        expect(
          screen.getAllByRole("button", { name: /^Import$/i })[0],
        ).toBeEnabled();
      });
      fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);
      await waitFor(() => {
        expect(mockPush).toHaveBeenCalledWith(
          "/workflows/editor/workflow_abc123",
        );
      });

      const importCalls = mockFetch.mock.calls.filter(([url]) =>
        String(url).includes("/import"),
      );
      expect(importCalls).toHaveLength(2);
      expect(importOperationId(importCalls[1][0])).toBe(operationId);
    });

    it("refuses a mismatched receipt and keeps the operation for retry", async () => {
      mockFetch.mockImplementation((url: string) => {
        if (url.includes("/import")) {
          const operationId = importOperationId(url);
          const other = `workflow-template:import:${operationId}-other`;
          return Promise.resolve(
            okResponse({
              ...verifiedImportReceipt(operationId),
              operation_id: other,
              audit_id: other,
              verification: {
                status: "verified",
                effect: "committed",
                audit_id: other,
              },
            }),
          );
        }
        return Promise.resolve(okResponse(TEMPLATES));
      });

      render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");
      fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);
      await waitFor(() => {
        expect(screen.getByRole("status")).toHaveTextContent(
          "Import not confirmed — retry to reuse this operation.",
        );
      });

      const importCall = mockFetch.mock.calls.find(([url]) =>
        String(url).includes("/import"),
      );
      const operationId = importOperationId(importCall[0]);
      const canonical = `workflow-template:import:${operationId}`;
      expect(screen.getByRole("status")).toHaveTextContent(
        `Import reference: ${canonical}`,
      );
      expect(screen.getByRole("status")).not.toHaveTextContent(`${canonical}-other`);
      expect(mockPush).not.toHaveBeenCalled();
      expect(toast.success).not.toHaveBeenCalled();
      expect(storedImportOperations()).toContain(operationId);
    });

    it("does not claim success or navigate for a legacy unverified 200", async () => {
      mockFetch.mockImplementation((url: string) =>
        url.includes("/import")
          ? Promise.resolve(
              okResponse({
                status: "success",
                workflow_id: "workflow_abc123",
                editor_url: "/workflows/editor/workflow_abc123",
              }),
            )
          : Promise.resolve(okResponse(TEMPLATES)),
      );

      render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");
      fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);
      await waitFor(() => {
        expect(screen.getByRole("status")).toHaveTextContent(
          "Import not confirmed — retry to reuse this operation.",
        );
      });

      const importCall = mockFetch.mock.calls.find(([url]) =>
        String(url).includes("/import"),
      );
      const operationId = importOperationId(importCall[0]);
      const canonical = `workflow-template:import:${operationId}`;
      expect(screen.getByRole("status")).toHaveTextContent(
        `Import reference: ${canonical}`,
      );
      expect(mockPush).not.toHaveBeenCalled();
      expect(toast.success).not.toHaveBeenCalled();
      expect(storedImportOperations()).toContain(operationId);
    });

    it("does not dispatch when import storage is unreadable", async () => {
      const getItem = jest
        .spyOn(window, "sessionStorage", "get")
        .mockImplementation(() => {
          throw new Error("storage blocked");
        });

      render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");
      fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);

      await waitFor(() => {
        expect(screen.getByRole("status")).toHaveTextContent(
          "browser storage is unavailable",
        );
        expect(screen.getByRole("status")).toHaveTextContent("Import reference:");
      });
      expect(mockFetch).not.toHaveBeenCalledWith(
        expect.stringContaining("/import"),
        expect.anything(),
      );
      expect(toast.error).not.toHaveBeenCalled();

      getItem.mockRestore();
    });

    it("allows a signed-in user with null tenant and workspace", async () => {
      mockUseSession.mockReturnValue({
        data: {
          user: {
            id: "single-user",
            tenant_id: null,
            workspace_id: null,
          },
        },
        status: "authenticated",
      });

      render(<MarketplacePage />);
      await screen.findByText("Lead Enrichment");
      fireEvent.click(screen.getAllByRole("button", { name: /^Import$/i })[0]);
      await waitFor(() => {
        expect(mockPush).toHaveBeenCalledWith(
          "/workflows/editor/workflow_abc123",
        );
      });

      const importCall = mockFetch.mock.calls.find(([url]) =>
        String(url).includes("/import"),
      );
      expect(importOperationId(importCall[0])).not.toBe("");
    });
  });
});
