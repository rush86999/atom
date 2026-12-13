import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";

jest.mock("@/lib/api", () => ({
  __esModule: true,
  apiClient: {
    get: jest.fn(),
    post: jest.fn(),
    put: jest.fn(),
  },
}));

import { apiClient } from "@/lib/api";
import { CanvasCapabilityPanel } from "../CanvasCapabilityPanel";

const STATE = {
  success: true,
  manifest: {
    schema_version: 1,
    base_component: "table",
    operations: ["read", "select", "calculate", "assess", "edit", "export", "bind"],
    data_binding: { subject_field: "Ref", measure_field: "Amount", status_field: "Status" },
    editable_fields: [],
    teaching_binding: { agent_id: "agent-1", scope_id: "task-1" },
    decision_options: ["APPROVE", "REVIEW", "DENY"],
    task_policy: "policy",
    outputs: ["xlsx"],
    required_approvals: [],
  },
  operations: {
    effective: ["read", "select", "calculate", "assess", "edit", "export", "bind"],
  },
  revision: 1,
  dataset: { columns: ["Ref", "Amount", "Status"], row_count: 3 },
};

function deterministicState(taskPolicy: string) {
  return {
    ...STATE,
    manifest: {
      ...STATE.manifest,
      assessment_mode: "deterministic",
      task_policy: taskPolicy,
      decision_rules: [{
        decision: "APPROVE",
        basis: "Score threshold",
        when: [{ field: "Score", op: "gte", value: "80" }],
      }],
    },
    dataset: { columns: ["Ref", "Score", "Status"], row_count: 3 },
  };
}

describe("CanvasCapabilityPanel guided decision rules", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    (apiClient.get as jest.Mock).mockResolvedValue({ data: STATE });
    (apiClient.put as jest.Mock).mockImplementation(async (_url: string, body: any) => ({
      data: {
        success: true,
        manifest: body.manifest,
        operations: STATE.operations,
        revision: 2,
        manifest_revision: "manifest-2",
        policy_revision: "policy-2",
      },
    }));
  });

  it("focuses the first incomplete condition and clears accessible guidance after correction", async () => {
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
    fireEvent.click(screen.getByTestId("capability-rule-add"));
    fireEvent.click(screen.getByTestId("capability-rule-add"));

    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-field"), {
      target: { value: "Amount" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-op"), {
      target: { value: "gte" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-value"), {
      target: { value: "10" },
    });

    fireEvent.change(screen.getByTestId("capability-rule-1-condition-0-field"), {
      target: { value: "Amount" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-1-condition-0-op"), {
      target: { value: "gte" },
    });

    const missingValue = screen.getByTestId("capability-rule-1-condition-0-value");
    fireEvent.click(screen.getByTestId("capability-guided-save"));

    await waitFor(() => expect(missingValue).toHaveFocus());
    const guidance = screen.getByText("Rule 2, condition 1: enter a value.");
    expect(guidance).toHaveAttribute("role", "alert");
    expect(screen.getAllByText(/Rule 2, condition 1: enter a value/i)).toHaveLength(1);
    expect(missingValue).toHaveAttribute("aria-invalid", "true");
    expect(missingValue).toHaveAttribute("aria-describedby", guidance.id);

    fireEvent.change(missingValue, { target: { value: "20" } });

    await waitFor(() => expect(screen.queryByText(/Rule 2, condition 1: enter a value/i)).not.toBeInTheDocument());
    expect(missingValue).not.toHaveAttribute("aria-invalid");
    expect(apiClient.put).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("capability-guided-save"));
    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
  });

  it("builds deterministic rules from fields without editing JSON", async () => {
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
    fireEvent.change(screen.getByTestId("capability-guided-subject"), {
      target: { value: "Ref" },
    });
    fireEvent.change(screen.getByTestId("capability-guided-measure"), {
      target: { value: "Amount" },
    });
    fireEvent.change(screen.getByTestId("capability-guided-status"), {
      target: { value: "Status" },
    });
    fireEvent.click(screen.getByTestId("capability-guided-editable-Amount"));
    fireEvent.click(screen.getByTestId("capability-rule-add"));

    fireEvent.change(screen.getByTestId("capability-rule-0-decision"), {
      target: { value: "APPROVE" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-field"), {
      target: { value: "Amount" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-op"), {
      target: { value: "gte" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-value"), {
      target: { value: "100" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-basis"), {
      target: { value: "Open and Amount at least 100" },
    });
    fireEvent.click(screen.getByTestId("capability-guided-save"));

    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [url, body] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(url).toBe("/api/canvas/canvas-1/capability/manifest");
    expect(body.manifest.assessment_mode).toBe("deterministic");
    expect(body.manifest.data_binding).toMatchObject({
      subject_field: "Ref",
      measure_field: "Amount",
      status_field: "Status",
    });
    expect(body.manifest.editable_fields).toEqual(["Amount"]);
    expect(body.manifest.decision_options).toEqual(["APPROVE", "REVIEW", "DENY"]);
    expect(body.manifest.decision_rules).toEqual([{
      decision: "APPROVE",
      basis: "Open and Amount at least 100",
      when: [{ field: "Amount", op: "gte", value: "100" }],
    }]);
    await waitFor(() => expect(screen.getByTestId("capability-result")).toHaveTextContent("manifest"));
  });

  it("blocks incomplete guided controls and keeps the draft for correction", async () => {
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
    fireEvent.click(screen.getByTestId("capability-rule-add"));
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-field"), {
      target: { value: "Amount" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-op"), {
      target: { value: "gte" },
    });
    fireEvent.click(screen.getByTestId("capability-guided-save"));

    await waitFor(() => expect(screen.getByText(/Rule 1, condition 1: enter a value/i)).toBeInTheDocument());
    expect(apiClient.put).not.toHaveBeenCalled();
    expect(screen.getByTestId("capability-rule-0-condition-0-field")).toHaveValue("Amount");
    expect(screen.getByTestId("capability-rule-0-condition-0-op")).toHaveValue("gte");
    expect(screen.getByTestId("capability-rule-0-condition-0-value")).toHaveValue("");
  });

  it("allows a corrected numeric threshold and preserves zero", async () => {
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
    fireEvent.click(screen.getByTestId("capability-rule-add"));
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-field"), {
      target: { value: "Amount" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-op"), {
      target: { value: "gte" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-value"), {
      target: { value: "not-a-number" },
    });
    fireEvent.click(screen.getByTestId("capability-guided-save"));

    await waitFor(() => expect(screen.getByText(/Rule 1, condition 1: enter a finite number/i)).toBeInTheDocument());
    expect(apiClient.put).not.toHaveBeenCalled();

    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-value"), {
      target: { value: "0" },
    });
    fireEvent.click(screen.getByTestId("capability-guided-save"));

    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [, body] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(body.manifest.decision_rules[0].when).toEqual([
      { field: "Amount", op: "gte", value: "0" },
    ]);
  });

  it("rejects malformed comma list members instead of silently dropping them", async () => {
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
    fireEvent.click(screen.getByTestId("capability-rule-add"));
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-field"), {
      target: { value: "Amount" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-op"), {
      target: { value: "in" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-value"), {
      target: { value: "0, ,10" },
    });
    fireEvent.click(screen.getByTestId("capability-guided-save"));

    await waitFor(() => expect(screen.getByText(/Rule 1, condition 1: remove empty list values/i)).toBeInTheDocument());
    expect(apiClient.put).not.toHaveBeenCalled();
    expect(screen.getByTestId("capability-rule-0-condition-0-value")).toHaveValue("0, ,10");
  });

  it("preserves zero list members and blank operators in valid controls", async () => {
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
    fireEvent.click(screen.getByTestId("capability-rule-add"));
    fireEvent.click(screen.getByTestId("capability-rule-add"));

    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-field"), {
      target: { value: "Amount" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-op"), {
      target: { value: "in" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-value"), {
      target: { value: "0, 10" },
    });

    fireEvent.change(screen.getByTestId("capability-rule-1-condition-0-field"), {
      target: { value: "Status" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-1-condition-0-op"), {
      target: { value: "blank" },
    });

    fireEvent.click(screen.getByTestId("capability-guided-save"));

    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [, body] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(body.manifest.decision_rules[0].when).toEqual([
      { field: "Amount", op: "in", value: ["0", "10"] },
    ]);
    expect(body.manifest.decision_rules[1].when).toEqual([
      { field: "Status", op: "blank" },
    ]);
  });

  it("adds the required REVIEW fallback when the labels omit it", async () => {
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
    fireEvent.change(screen.getByTestId("capability-guided-decisions"), {
      target: { value: "APPROVE, DENY" },
    });
    fireEvent.click(screen.getByTestId("capability-rule-add"));
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-field"), {
      target: { value: "Status" },
    });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-value"), {
      target: { value: "Closed" },
    });
    fireEvent.click(screen.getByTestId("capability-guided-save"));

    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [, body] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(body.manifest.decision_options).toContain("REVIEW");
    expect(body.manifest.decision_rules[0].when).toEqual([
      { field: "Status", op: "eq", value: "Closed" },
    ]);
  });

  it("regenerates a previously generated summary when the rule threshold changes", async () => {
    const loaded = deterministicState("Rule 1: APPROVE when Score is at least 80.");
    (apiClient.get as jest.Mock).mockResolvedValue({ data: loaded });
    const { unmount } = render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));

    const policy = screen.getByTestId("capability-guided-policy") as HTMLTextAreaElement;
    expect(policy.value).toBe("Rule 1: APPROVE when Score is at least 80.");

    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-value"), {
      target: { value: "90" },
    });
    await waitFor(() => expect(policy.value).toBe("Rule 1: APPROVE when Score is at least 90."));

    fireEvent.click(screen.getByTestId("capability-guided-save"));
    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [, body] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(body.manifest.task_policy).toBe("Rule 1: APPROVE when Score is at least 90.");
    await waitFor(() => expect(policy.value).toBe("Rule 1: APPROVE when Score is at least 90."));

    unmount();
    (apiClient.get as jest.Mock).mockResolvedValue({
      data: { ...loaded, manifest: body.manifest, revision: 3 },
    });
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
    await waitFor(() => expect(screen.getByTestId("capability-guided-policy")).toHaveValue(
      "Rule 1: APPROVE when Score is at least 90.",
    ));
  });

  it("refreshes a generated summary when raw JSON rules change without editing the policy", async () => {
    const loaded = deterministicState("Rule 1: APPROVE when Score is at least 80.");
    (apiClient.get as jest.Mock).mockResolvedValue({ data: loaded });
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));

    const manifest = screen.getByTestId("capability-manifest") as HTMLTextAreaElement;
    const edited = JSON.parse(manifest.value);
    edited.decision_rules[0].when[0].value = "90";
    fireEvent.change(manifest, { target: { value: JSON.stringify(edited, null, 2) } });
    fireEvent.click(screen.getByTestId("capability-save-manifest"));

    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [, body] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(body.manifest.task_policy).toBe("Rule 1: APPROVE when Score is at least 90.");
  });

  it("generates a summary for a blank deterministic raw JSON manifest with valid rules", async () => {
    const loaded = deterministicState("Loaded custom policy");
    (apiClient.get as jest.Mock).mockResolvedValue({ data: loaded });
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));

    const manifest = screen.getByTestId("capability-manifest") as HTMLTextAreaElement;
    const edited = JSON.parse(manifest.value);
    edited.task_policy = "";
    edited.decision_rules[0].when[0].value = "90";
    fireEvent.change(manifest, { target: { value: JSON.stringify(edited, null, 2) } });
    fireEvent.click(screen.getByTestId("capability-save-manifest"));

    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [, body] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(body.manifest.task_policy).toBe("Rule 1: APPROVE when Score is at least 90.");
  });

  it("preserves custom and explicitly changed summaries when raw JSON rules change", async () => {
    const loaded = deterministicState("Loaded custom policy");
    const onChanged = jest.fn();
    (apiClient.get as jest.Mock).mockResolvedValue({ data: loaded });
    render(<CanvasCapabilityPanel canvasId="canvas-1" onChanged={onChanged} />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));

    let manifest = screen.getByTestId("capability-manifest") as HTMLTextAreaElement;
    let edited = JSON.parse(manifest.value);
    edited.decision_rules[0].when[0].value = "90";
    fireEvent.change(manifest, { target: { value: JSON.stringify(edited, null, 2) } });
    fireEvent.click(screen.getByTestId("capability-save-manifest"));

    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [, firstBody] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(firstBody.manifest.task_policy).toBe("Loaded custom policy");
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
    manifest = screen.getByTestId("capability-manifest") as HTMLTextAreaElement;
    edited = JSON.parse(manifest.value);
    edited.task_policy = "Manual review policy";
    edited.decision_rules[0].when[0].value = "95";
    fireEvent.change(manifest, { target: { value: JSON.stringify(edited, null, 2) } });
    fireEvent.click(screen.getByTestId("capability-save-manifest"));

    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(2));
    const [, secondBody] = (apiClient.put as jest.Mock).mock.calls[1];
    expect(secondBody.manifest.task_policy).toBe("Manual review policy");
  });

  it("preserves a manually customized summary when rules change", async () => {
    const loaded = deterministicState("Loaded custom policy");
    (apiClient.get as jest.Mock).mockResolvedValue({ data: loaded });
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));

    const policy = screen.getByTestId("capability-guided-policy") as HTMLTextAreaElement;
    expect(policy.value).toBe("Loaded custom policy");

    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-value"), {
      target: { value: "90" },
    });
    expect(policy.value).toBe("Loaded custom policy");

    fireEvent.change(policy, { target: { value: "Manual review policy" } });
    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-value"), {
      target: { value: "95" },
    });
    expect(policy.value).toBe("Manual review policy");

    fireEvent.click(screen.getByTestId("capability-guided-save"));
    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [, body] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(body.manifest.task_policy).toBe("Manual review policy");
  });

  it("treats clearing the summary as automatic and regenerates it from the rules", async () => {
    const loaded = deterministicState("Manual review policy");
    (apiClient.get as jest.Mock).mockResolvedValue({ data: loaded });
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));

    const policy = screen.getByTestId("capability-guided-policy") as HTMLTextAreaElement;
    fireEvent.change(policy, { target: { value: "" } });
    await waitFor(() => expect(policy.value).toBe("Rule 1: APPROVE when Score is at least 80."));

    fireEvent.change(screen.getByTestId("capability-rule-0-condition-0-value"), {
      target: { value: "90" },
    });
    await waitFor(() => expect(policy.value).toBe("Rule 1: APPROVE when Score is at least 90."));

    fireEvent.click(screen.getByTestId("capability-guided-save"));
    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [, body] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(body.manifest.task_policy).toBe("Rule 1: APPROVE when Score is at least 90.");
  });

  it("saves an explicitly selected currency column", async () => {
    (apiClient.get as jest.Mock).mockResolvedValue({
      data: { ...STATE, dataset: { columns: ["Ref", "Amount", "Status", "Currency"], row_count: 3 } },
    });
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
    fireEvent.change(screen.getByTestId("capability-guided-subject"), {
      target: { value: "Ref" },
    });
    fireEvent.change(screen.getByTestId("capability-guided-measure"), {
      target: { value: "Amount" },
    });
    fireEvent.change(screen.getByTestId("capability-guided-currency"), {
      target: { value: "Currency" },
    });
    fireEvent.click(screen.getByTestId("capability-save-mappings"));

    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [, body] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(body.manifest.data_binding).toMatchObject({
      subject_field: "Ref",
      measure_field: "Amount",
      currency_field: "Currency",
    });
  });

  it("displays a saved currency mapping and lets the user clear it", async () => {
    const loaded = {
      ...STATE,
      manifest: {
        ...STATE.manifest,
        data_binding: { ...STATE.manifest.data_binding, currency_field: "Currency" },
      },
      dataset: { columns: ["Ref", "Amount", "Status", "Currency"], row_count: 3 },
    };
    (apiClient.get as jest.Mock).mockResolvedValue({ data: loaded });
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));

    const currency = screen.getByTestId("capability-guided-currency");
    expect(currency).toHaveValue("Currency");

    fireEvent.change(currency, { target: { value: "" } });
    fireEvent.click(screen.getByTestId("capability-save-mappings"));

    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const [, body] = (apiClient.put as jest.Mock).mock.calls[0];
    expect(body.manifest.data_binding.currency_field).toBe("");
  });

  it("saves column mappings without rules and leaves policy and assessment mode alone", async () => {
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));

    const policyBefore = (screen.getByTestId("capability-guided-policy") as HTMLTextAreaElement).value;
    fireEvent.change(screen.getByTestId("capability-guided-currency"), {
      target: { value: "Amount" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save column mappings/i }));

    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));
    const body = (apiClient.put as jest.Mock).mock.calls[0][1];
    expect(body.manifest.data_binding).toMatchObject({
      subject_field: "Ref",
      measure_field: "Amount",
      status_field: "Status",
      currency_field: "Amount",
    });
    expect(body.manifest.decision_rules).toBeUndefined();
    expect(body.manifest.assessment_mode).toBeUndefined();
    expect(body.manifest.task_policy).toBe("policy");
    expect(screen.getByTestId("capability-guided-policy")).toHaveValue(policyBefore);
  });

  it("keeps an unsaved guided rule when saving column mappings", async () => {
    (apiClient.get as jest.Mock).mockResolvedValue({ data: deterministicState("policy") });
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));

    const policyBefore = (screen.getByTestId("capability-guided-policy") as HTMLTextAreaElement).value;
    fireEvent.change(screen.getByDisplayValue("Score threshold"), {
      target: { value: "Unsaved basis" },
    });
    expect(screen.getByDisplayValue("Unsaved basis")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Save column mappings/i }));
    await waitFor(() => expect(apiClient.put).toHaveBeenCalledTimes(1));

    expect(screen.getByDisplayValue("Unsaved basis")).toBeInTheDocument();
    expect(screen.getByTestId("capability-guided-policy")).toHaveValue(policyBefore);
  });

  it("reload presents updated policy after a stale export before retry", async () => {
    const snap = (version: string) => {
      const state = deterministicState(`policy ${version}`);
      return {
        ...state,
        manifest: { ...state.manifest, manifest_revision: version },
        dataset: { ...state.dataset, source: { source_version: "s1" } },
      };
    };
    (apiClient.get as jest.Mock)
      .mockResolvedValueOnce({ data: snap("old") })
      .mockResolvedValue({ data: snap("new") });
    (apiClient.post as jest.Mock).mockRejectedValue({
      response: { status: 409, data: { error: { code: "stale_manifest", message: "Rules changed" } } },
    });
    render(<CanvasCapabilityPanel canvasId="canvas-1" />);
    await screen.findByTestId("capability-effective");
    fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
    expect(screen.getByTestId("capability-guided-policy")).toHaveValue("policy old");
    fireEvent.click(screen.getByTestId("capability-export"));
    fireEvent.click(await screen.findByTestId("capability-export-reload"));
    await waitFor(() => expect(screen.getByTestId("capability-guided-policy")).toHaveValue("policy new"));
    expect(apiClient.post).toHaveBeenCalledTimes(1);
  });
});
