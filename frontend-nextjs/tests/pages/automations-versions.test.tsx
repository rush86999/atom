/**
 * VersionHistoryPage tests (pages/automations/versions.tsx)
 *
 * Current versions journey: the page forwards flowId to FlowVersioning, which
 * owns restore (persisted rollback + verified readback), view (historical
 * snapshot), and compare (server diff) through the normal API client.
 */

import React from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import VersionHistoryPage from "@/pages/automations/versions";
import { apiClient } from "@/lib/api-client";

const mockPush = jest.fn();
const mockToast = jest.fn();

jest.mock("next/router", () => ({
  __esModule: true,
  useRouter: () => ({
    push: (...args: any[]) => mockPush(...args),
    query: { flowId: "flow-9" },
  }),
}));

jest.mock("@/components/ui/use-toast", () => ({
  useToast: () => ({ toast: (...args: any[]) => mockToast(...args) }),
}));

jest.mock("@/lib/api-client", () => ({
  __esModule: true,
  apiClient: { get: jest.fn(), post: jest.fn() },
  default: { get: jest.fn(), post: jest.fn() },
}));

const mockedGet = apiClient.get as jest.Mock;
const mockedPost = apiClient.post as jest.Mock;
const FLOW_ID = "flow-9";

const axiosResponse = (data: any, headers: Record<string, string> = {}) => ({
  data,
  status: 200,
  statusText: "OK",
  headers,
});

const activeDefinition = () => ({
  id: FLOW_ID,
  name: "Synthetic Support Triage",
  version: "2.0.0",
  nodes: [
    { id: "n1", title: "Intake" },
    { id: "n2", title: "Route Ticket" },
  ],
  connections: [{ from: "n1", to: "n2" }],
});

const initialHistory = () => [
  {
    workflow_id: FLOW_ID,
    version: "2.0.0",
    version_type: "minor",
    change_type: "auto",
    created_at: "2026-01-02T10:00:00Z",
    created_by: "alice",
    commit_message: "Add routing step",
    tags: [],
    parent_version: "1.0.0",
    branch_name: "main",
    checksum: "sum-2",
    is_active: true,
  },
  {
    workflow_id: FLOW_ID,
    version: "1.0.0",
    version_type: "major",
    change_type: "auto",
    created_at: "2026-01-01T10:00:00Z",
    created_by: "bob",
    commit_message: "Initial draft",
    tags: [],
    parent_version: null,
    branch_name: "main",
    checksum: "sum-1",
    is_active: false,
  },
];

const snapshotFixture = {
  workflow_id: FLOW_ID,
  version: "1.0.0",
  workflow_data: {
    name: "Synthetic Support Triage",
    description: "Historical synthetic definition",
    version: "1.0.0",
    nodes: [{ id: "n1", title: "Intake" }],
    connections: [],
  },
  metadata: {},
  checksum: "sum-1",
};

const diffFixture = {
  workflow_id: FLOW_ID,
  from_version: "1.0.0",
  to_version: "2.0.0",
  impact_level: "medium",
  added_steps_count: 1,
  removed_steps_count: 0,
  modified_steps_count: 1,
  structural_changes: ["Added synthetic approval step"],
  dependency_changes: [],
  parametric_changes: {},
  metadata_changes: {},
};

describe("VersionHistoryPage", () => {
  let activeBody: Record<string, any>;
  let activeEtag: string;
  let history: any[];

  beforeEach(() => {
    jest.clearAllMocks();
    activeBody = activeDefinition();
    activeEtag = "rev-1";
    history = initialHistory();

    mockedGet.mockImplementation(async (url: string) => {
      if (url === `/api/v1/workflows/workflows/${FLOW_ID}`) {
        return axiosResponse(activeBody, { etag: activeEtag });
      }
      if (url === `/api/v1/workflows/${FLOW_ID}/versions`) {
        return axiosResponse(history);
      }
      if (url === `/api/v1/workflows/${FLOW_ID}/versions/1.0.0/data`) {
        return axiosResponse({ success: true, data: snapshotFixture });
      }
      if (
        url ===
        `/api/v1/workflows/${FLOW_ID}/versions/compare?from_version=1.0.0&to_version=2.0.0`
      ) {
        return axiosResponse(diffFixture);
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    mockedPost.mockImplementation(async (url: string) => {
      if (url !== `/api/v1/workflows/${FLOW_ID}/rollback`) {
        throw new Error(`Unexpected POST ${url}`);
      }
      activeBody = { ...activeBody, version: "1.0.0" };
      activeEtag = "rev-2";
      history = [
        {
          workflow_id: FLOW_ID,
          version: "3.0.0",
          version_type: "patch",
          change_type: "rollback",
          created_at: "2026-01-03T10:00:00Z",
          created_by: "alice",
          commit_message: "Rollback to 1.0.0",
          tags: [],
          parent_version: "2.0.0",
          branch_name: "main",
          checksum: "sum-3",
          is_active: true,
        },
        ...history,
      ];
      return axiosResponse({
        success: true,
        data: {
          workflow_id: FLOW_ID,
          rollback_version: "3.0.0",
          target_version: "1.0.0",
          created_at: "2026-01-03T10:00:00Z",
          status: "active_restored",
          active_restored: true,
          history_recorded: true,
          history_finalized: true,
          possible_effect: true,
          revision: "rev-2",
          active_revision: "rev-2",
          operation_id: "op-synthetic-1",
        },
        message: "Restored synthetic workflow to version 1.0.0",
      });
    });
  });

  test("renders FlowVersioning with the flowId query param", async () => {
    const { container } = render(<VersionHistoryPage />);
    expect(await screen.findByText("Synthetic Support Triage")).toBeInTheDocument();
    expect(await screen.findByText("2 versions")).toBeInTheDocument();
    expect(screen.getByText("Add routing step")).toBeInTheDocument();
    expect(container.querySelector(".h-screen > .h-full")).not.toBeNull();
    expect(mockedGet).toHaveBeenCalledWith(`/api/v1/workflows/workflows/${FLOW_ID}`);
    expect(mockedGet).toHaveBeenCalledWith(`/api/v1/workflows/${FLOW_ID}/versions`);
    expect(mockedGet).not.toHaveBeenCalledWith("/api/v1/workflows/workflows");
    expect(mockPush).not.toHaveBeenCalled();
  });

  test("restoring a version persists through rollback and shows verified success feedback", async () => {
    const user = userEvent.setup();
    render(<VersionHistoryPage />);
    await screen.findByText("Initial draft");
    await user.click(screen.getAllByText("Initial draft")[0]);
    await user.click(screen.getByRole("button", { name: /^restore$/i }));
    await user.type(screen.getByLabelText(/reason for restore/i), "Roll back synthetic bad deploy");
    await user.click(screen.getByRole("button", { name: /confirm restore/i }));

    expect(await screen.findByRole("status")).toHaveTextContent(
      "Restored active workflow to version 1.0.0. Active definition verified and version history reloaded."
    );
    expect(mockedPost).toHaveBeenCalledWith(
      `/api/v1/workflows/${FLOW_ID}/rollback`,
      {
        target_version: "1.0.0",
        rollback_reason: "Roll back synthetic bad deploy",
        expected_revision: "rev-1",
      },
      expect.objectContaining({
        headers: { "If-Match": "rev-1" },
        retry: false,
      })
    );
    expect(await screen.findByText("Rollback to 1.0.0")).toBeInTheDocument();
    expect(mockedGet).toHaveBeenCalledWith(`/api/v1/workflows/workflows/${FLOW_ID}`);
    expect(mockedGet).toHaveBeenCalledWith(`/api/v1/workflows/${FLOW_ID}/versions`);
    expect(mockToast).not.toHaveBeenCalled();
    expect(mockPush).not.toHaveBeenCalled();
  });

  test("viewing a version loads the historical snapshot without a legacy builder redirect", async () => {
    const user = userEvent.setup();
    render(<VersionHistoryPage />);
    await screen.findByText("Initial draft");
    await user.click(screen.getAllByText("Initial draft")[0]);
    await user.click(screen.getByRole("button", { name: /^view$/i }));

    expect(await screen.findByText("Intake")).toBeInTheDocument();
    expect(screen.getByText("Historical synthetic definition")).toBeInTheDocument();
    expect(screen.getByText("sum-1")).toBeInTheDocument();
    expect(mockedGet).toHaveBeenCalledWith(
      `/api/v1/workflows/${FLOW_ID}/versions/1.0.0/data`
    );
    expect(mockPush).not.toHaveBeenCalled();
    expect(mockToast).not.toHaveBeenCalled();
  });

  test("comparing versions renders the server comparison without a legacy toast", async () => {
    const user = userEvent.setup();
    render(<VersionHistoryPage />);
    await screen.findByText("Initial draft");
    await user.click(screen.getAllByText("Initial draft")[0]);
    await user.click(screen.getByRole("button", { name: /^compare$/i }));
    expect(
      screen.getByText(/select another version to compare with v1\.0\.0/i)
    ).toBeInTheDocument();
    await user.click(screen.getAllByText("Add routing step")[0]);

    expect(await screen.findByText("Comparison: v1.0.0 → v2.0.0")).toBeInTheDocument();
    expect(screen.getByText("Added synthetic approval step")).toBeInTheDocument();
    expect(mockedGet).toHaveBeenCalledWith(
      `/api/v1/workflows/${FLOW_ID}/versions/compare?from_version=1.0.0&to_version=2.0.0`
    );
    expect(mockToast).not.toHaveBeenCalled();
    expect(mockPush).not.toHaveBeenCalled();
  });
});
