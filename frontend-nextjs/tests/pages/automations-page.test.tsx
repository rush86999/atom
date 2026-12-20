/**
 * AutomationsPage tests (pages/automations.tsx, was 0% coverage)
 *
 * Covers: header + tab navigation, per-tab child panels, the
 * New Automation trigger counter, canonical workflow catalog rendering in
 * Templates, agent generator callbacks (generated/deployed), and the
 * schedule link.
 */

import React from "react";
import { render, screen, fireEvent, act } from "@testing-library/react";
import AutomationsPage from "@/pages/automations";

let latestWorkflowProps: any = null;
jest.mock("@/components/WorkflowAutomation", () => ({
  __esModule: true,
  default: (props: any) => {
    latestWorkflowProps = props;
    return <div data-testid="workflow-automation">Flows</div>;
  },
}));

let latestCatalogProps: any = null;
jest.mock("@/components/Automations/WorkflowTemplateCatalog", () => ({
  __esModule: true,
  default: (props: any) => {
    latestCatalogProps = props;
    return <div data-testid="workflow-template-catalog">Workflow Templates</div>;
  },
}));

let latestTablesProps: any = null;
jest.mock("@/components/Automations/WorkflowTables", () => ({
  __esModule: true,
  default: (props: any) => {
    latestTablesProps = props;
    return <div data-testid="workflow-tables">Tables</div>;
  },
}));

let latestVersioningProps: any = null;
jest.mock("@/components/Automations/FlowVersioning", () => ({
  __esModule: true,
  default: (props: any) => {
    latestVersioningProps = props;
    return <div data-testid="flow-versioning">Versions</div>;
  },
}));

let latestGeneratorProps: any = null;
jest.mock("@/components/Automations/AgentWorkflowGenerator", () => ({
  __esModule: true,
  default: (props: any) => {
    latestGeneratorProps = props;
    return <div data-testid="agent-generator">Agents</div>;
  },
}));

const mockUseUserRole = jest.fn();
jest.mock("@/lib/user-role", () => ({
  __esModule: true,
  useUserRole: (...args: any[]) => mockUseUserRole(...args),
}));

let mockRouterQuery: Record<string, any> = {};
jest.mock("next/router", () => ({
  __esModule: true,
  useRouter: () => ({
    query: mockRouterQuery,
    pathname: "/automations",
    route: "/automations",
    asPath: "/automations",
    isReady: true,
    push: jest.fn(),
    replace: jest.fn(),
    prefetch: jest.fn().mockResolvedValue(undefined),
    back: jest.fn(),
    forward: jest.fn(),
    reload: jest.fn(),
    events: { on: jest.fn(), off: jest.fn(), emit: jest.fn() },
  }),
}));

describe("AutomationsPage", () => {
  let consoleLogSpy: jest.SpyInstance;

  beforeEach(() => {
    jest.clearAllMocks();
    mockUseUserRole.mockReturnValue({
      role: "team_lead",
      userId: "user-1",
      level: 4,
      isSupervisor: true,
      isAdmin: false,
      loading: false,
    });
    latestWorkflowProps = null;
    latestCatalogProps = null;
    latestTablesProps = null;
    latestVersioningProps = null;
    latestGeneratorProps = null;
    mockRouterQuery = {};
    consoleLogSpy = jest.spyOn(console, "log").mockImplementation(() => {});
  });

  afterEach(() => {
    consoleLogSpy.mockRestore();
  });

  test("renders header, schedule link, and all tab buttons", () => {
    render(<AutomationsPage />);
    expect(screen.getByText("Automations")).toBeInTheDocument();
    expect(screen.getByText(/Build workflows with AI/)).toBeInTheDocument();
    expect(screen.getByText("Schedule").closest("a")?.getAttribute("href")).toBe(
      "/workflows/schedule"
    );
    expect(screen.getByRole("button", { name: /New Automation/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Flows/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /AI Agents/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Templates/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Tables/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Versions/ })).toBeInTheDocument();
  });

  test("defaults to the flows tab and switches through every tab", () => {
    render(<AutomationsPage />);
    expect(screen.getByTestId("workflow-automation")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /AI Agents/ }));
    expect(screen.getByTestId("agent-generator")).toBeInTheDocument();
    expect(screen.queryByTestId("workflow-automation")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Templates/ }));
    expect(screen.getByTestId("workflow-template-catalog")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Tables/ }));
    expect(screen.getByTestId("workflow-tables")).toBeInTheDocument();
    expect(latestTablesProps.className).toBe("h-[calc(100vh-120px)]");

    fireEvent.click(screen.getByRole("button", { name: /Versions/ }));
    expect(screen.getByTestId("flow-versioning")).toBeInTheDocument();
    expect(screen.queryByTestId("workflow-template-catalog")).not.toBeInTheDocument();
    expect(latestVersioningProps.className).toBe("h-[calc(100vh-120px)]");
    expect(latestVersioningProps.flowId).toBeUndefined();
  });

  test("passes the flowId deep-link query parameter to Versions while keeping Templates", () => {
    mockRouterQuery = { flowId: "flow-123" };
    render(<AutomationsPage />);

    fireEvent.click(screen.getByRole("button", { name: /Templates/ }));
    expect(screen.getByTestId("workflow-template-catalog")).toBeInTheDocument();
    expect(latestCatalogProps.heading).toBe("Automation Templates");

    fireEvent.click(screen.getByRole("button", { name: /Versions/ }));
    expect(screen.getByTestId("flow-versioning")).toBeInTheDocument();
    expect(screen.queryByTestId("workflow-template-catalog")).not.toBeInTheDocument();
    expect(latestVersioningProps.flowId).toBe("flow-123");
  });

  test("members can schedule and read tabs but cannot author new automations or use AI agents", () => {
    mockUseUserRole.mockReturnValue({
      role: "member",
      userId: "user-2",
      level: 3,
      isSupervisor: false,
      isAdmin: false,
      loading: false,
    });

    render(<AutomationsPage />);
    expect(screen.getByText("Schedule").closest("a")?.getAttribute("href")).toBe(
      "/workflows/schedule"
    );
    expect(screen.queryByRole("button", { name: /New Automation/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /AI Agents/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Flows/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Templates/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Tables/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Versions/ })).toBeInTheDocument();
  });

  test("New Automation returns to flows tab and bumps the trigger counter", () => {
    render(<AutomationsPage />);
    expect(latestWorkflowProps.triggerNew).toBe(0);

    fireEvent.click(screen.getByRole("button", { name: /Templates/ }));
    expect(screen.queryByTestId("workflow-automation")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /New Automation/ }));
    expect(screen.getByTestId("workflow-automation")).toBeInTheDocument();
    expect(latestWorkflowProps.triggerNew).toBe(1);
  });

  test("templates tab renders the canonical catalog without the former fake action", () => {
    render(<AutomationsPage />);
    fireEvent.click(screen.getByRole("button", { name: /Templates/ }));

    expect(screen.getByTestId("workflow-template-catalog")).toBeInTheDocument();
    expect(screen.queryByTestId("template-gallery")).not.toBeInTheDocument();
    expect(latestCatalogProps.heading).toBe("Automation Templates");
    expect(latestCatalogProps.onUseTemplate).toBeUndefined();
    expect(screen.queryByTestId("workflow-automation")).not.toBeInTheDocument();
  });

  test("agent generator logs generated workflows", () => {
    render(<AutomationsPage />);
    fireEvent.click(screen.getByRole("button", { name: /AI Agents/ }));

    act(() => {
      latestGeneratorProps.onWorkflowGenerated({ id: "wf-1" });
    });
    expect(consoleLogSpy).toHaveBeenCalledWith("Generated:", { id: "wf-1" });
  });

  test("a server-confirmed deployment returns to the flows tab", () => {
    render(<AutomationsPage />);
    fireEvent.click(screen.getByRole("button", { name: /AI Agents/ }));

    act(() => {
      // The child only invokes this after a verified durable server result.
      latestGeneratorProps.onDeployWorkflow(
        { id: "wf-2" },
        { status: "deployed", workflow_id: "wf-2" }
      );
    });
    expect(consoleLogSpy).toHaveBeenCalledWith(
      "Deployed:",
      { status: "deployed", workflow_id: "wf-2" }
    );
    expect(screen.getByTestId("workflow-automation")).toBeInTheDocument();
    expect(latestGeneratorProps.className).toBe("h-[calc(100vh-120px)]");
  });
});
