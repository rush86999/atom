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
    decision_options: ["APPROVE", "REVIEW"],
    task_policy: "policy",
    outputs: ["xlsx"],
    required_approvals: [],
  },
  operations: {
    effective: ["read", "select", "calculate", "assess", "edit", "export", "bind"],
  },
  revision: 1,
  dataset: { columns: ["Ref", "Amount"], row_count: 2 },
};

const DRAFT = {
  success: true,
  operation: "assess",
  certified: true,
  authorized: false,
  rendered: "",
  rendered_suppressed: true,
  execution_id: "exec-1",
  assessments: [
    { subject_id: "R-1", decision: "APPROVE", evidence_refs: [] },
  ],
  clarification: { state: "none", requirements: [], open_count: 0 },
};

function openClarification(requirements: any[]) {
  return {
    ...DRAFT,
    certified: true,
    authorized: false,
    clarification: {
      state: "open",
      open_count: requirements.filter((item) => !item.answer).length,
      requirements,
    },
  };
}

function fullClarification() {
  return {
    ...DRAFT,
    certified: true,
    authorized: true,
    execution_id: "exec-2",
    clarification_resumed: true,
    clarification: { state: "none", requirements: [], open_count: 0 },
  };
}

function mockApi() {
  (apiClient.get as jest.Mock).mockImplementation(async (url: string) => {
    if (String(url).includes("/capability/decisions")) {
      return { data: { success: true, decisions: { "R-1": "APPROVE" } } };
    }
    return { data: STATE };
  });
  (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
    if (String(url).endsWith("/clarify")) {
      return { data: fullClarification() };
    }
    if (String(url).endsWith("/approve")) {
      return {
        data: {
          success: true,
          authorization: { state: "authorized", approved_by: "owner-1" },
        },
      };
    }
    return { data: DRAFT };
  });
}

async function openAndAssess() {
  render(<CanvasCapabilityPanel canvasId="canvas-1" />);
  await waitFor(() => expect(screen.getByTestId("capability-effective")).toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name: /Data operations/i }));
  fireEvent.click(screen.getByTestId("capability-assess"));
  await waitFor(() => expect(screen.getByTestId("capability-assessment-state")).toBeInTheDocument());
}

function clarificationCalls() {
  return (apiClient.post as jest.Mock).mock.calls
    .filter(([url]) => String(url).endsWith("/clarify"));
}

describe("CanvasCapabilityPanel assessment treatment", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockApi();
  });

it("expands only the requested record's evidence details without fetching or approving", async () => {
  const record = (id: string, decision: string, source: string) => ({
    subject_id: id, decision,
    evidence_refs: [{ row_ref: `row ${id}`, evidence_id: `ev-${id}`, values: [`v-${id}-a`, `v-${id}-b`], source_identity: `evidence-${source}` }],
    basis: [`b-${id}-a`, `b-${id}-b`, `u-${id}`], unresolved_requirements: [`u-${id}`], source_identity: source,
  });
  (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
    data: { ...DRAFT, assessments: [record("0007", "APPROVE", "src-0007"), record("7", "REVIEW", "src-7")] },
  }));
  await openAndAssess();
  const summary = (id: string) => screen.getByLabelText(`Review evidence for ${id}`);
  const details = (id: string) => summary(id).closest("details") as HTMLElement;
  expect(details("0007")).not.toHaveAttribute("open");
  expect(details("7")).not.toHaveAttribute("open");
  const before = [apiClient.get, apiClient.post].map(c => (c as jest.Mock).mock.calls.length);
  fireEvent.click(summary("0007"));
  const first = details("0007"), second = details("7"), text = first.textContent ?? "";
  expect(first).toHaveAttribute("open");
  expect(second).not.toHaveAttribute("open");
  ["row 0007", "ev-0007", "v-0007-a", "v-0007-b", "b-0007-a", "b-0007-b", "u-0007"].forEach(s => expect(text).toContain(s));
  expect((text.match(/u-0007/g) ?? []).length).toBe(1);
  ["row 7", "ev-7", "v-7-a", "v-7-b", "b-7-a", "b-7-b", "u-7", "src-0007", "evidence-src-0007", "src-7", "evidence-src-7"].forEach(s => expect(text).not.toContain(s));
  expect([apiClient.get, apiClient.post].map(c => (c as jest.Mock).mock.calls.length)).toEqual(before);
  expect((apiClient.post as jest.Mock).mock.calls.some(([url]) => String(url).endsWith("/approve"))).toBe(false);
});

it("keeps malformed evidence entries and missing fields readable without raw objects", async () => {
  (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
    data: { ...DRAFT, assessments: [
      { subject_id: "malformed-1", decision: "REVIEW", evidence_refs: [null, "broken-evidence-entry", { row_ref: null, evidence_id: { raw: "RAW_EVIDENCE_ID_OBJECT" }, values: [null, { raw: "RAW_VALUE_OBJECT" }], source_identity: "evidence-src-malformed" }], source_identity: "src-malformed" },
      { subject_id: "empty-1", decision: "APPROVE", evidence_refs: [], source_identity: "src-empty" },
    ] },
  }));
  await openAndAssess();
  const summary = (id: string) => screen.getByLabelText(`Review evidence for ${id}`);
  fireEvent.click(summary("malformed-1"));
  fireEvent.click(summary("empty-1"));
  const malformed = (summary("malformed-1").closest("details") as HTMLElement).textContent ?? "";
  const empty = (summary("empty-1").closest("details") as HTMLElement).textContent ?? "";
  expect(summary("malformed-1").closest("details")).toHaveAttribute("open");
  expect(summary("empty-1").closest("details")).toHaveAttribute("open");
  ["[object Object]", "RAW_EVIDENCE_ID_OBJECT", "RAW_VALUE_OBJECT", '{"', "src-malformed", "evidence-src-malformed"].forEach(s => expect(malformed).not.toContain(s));
  [/\bundefined\b/, /\bnull\b/].forEach(r => expect(malformed).not.toMatch(r));
  expect(empty).toContain("No evidence recorded");
  ["[object Object]", "src-empty"].forEach(s => expect(empty).not.toContain(s));
  expect(empty).not.toMatch(/\bundefined\b/);
});

  it("renders deterministic rule clarifications as cell corrections without free text", async () => {
    (apiClient.post as jest.Mock).mockImplementationOnce(async () => ({
      data: {
        ...DRAFT,
        clarification: {
          state: "open",
          open_count: 1,
          requirements: [{
            subject: "R-2",
            requirement: "Amount is blank.",
            answer: null,
          }],
        },
        qualification: { status: "deterministic_rules" },
      },
    }));
    await openAndAssess();
    expect(screen.getByTestId("capability-deterministic-clarification")).toBeInTheDocument();
    expect(screen.getByText(/R-2: Amount is blank\./)).toBeInTheDocument();
    expect(screen.queryByTestId("capability-clarification")).not.toBeInTheDocument();
    expect(screen.queryByTestId("capability-clarification-submit")).not.toBeInTheDocument();
    expect(screen.getByText(/Row \(header row 1\), Column, and Value/)).toBeInTheDocument();
    expect(screen.getByText(/source file remains unchanged/i)).toBeInTheDocument();
  });

  it("labels an unapproved assessment as a draft and approves the exact execution", async () => {
    await openAndAssess();
    expect(screen.getByText(/Draft assessment — not authorized/i)).toBeInTheDocument();
    expect(screen.getByTestId("capability-assess-approve")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("capability-assess-approve"));
    await waitFor(() =>
      expect(screen.getByText(/Authorized assessment/i)).toBeInTheDocument());
    expect(screen.getByTestId("capability-decisions")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("capability-decisions"));
    await waitFor(() =>
      expect(screen.getByTestId("capability-decisions-result")).toHaveTextContent("R-1: APPROVE"));
  });

  it("preserves the single-subject legacy payload without a requirement id", async () => {
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/clarify")) {
        return { data: fullClarification() };
      }
      return {
        data: openClarification([{
          subject: "R-2",
          requirement: "Confirm the amount for R-2.",
          answer: null,
        }]),
      };
    });

    await openAndAssess();
    expect(screen.getByTestId("capability-clarification")).toBeInTheDocument();
    const input = screen.getByLabelText("Clarification answer R-2");
    fireEvent.change(input, { target: { value: "95.00" } });
    fireEvent.click(screen.getByTestId("capability-clarification-submit"));

    await waitFor(() =>
      expect(screen.getByText(/Authorized assessment/i)).toBeInTheDocument());
    expect(clarificationCalls()[0][1]).toEqual({
      answers: [{ subject: "R-2", answer: "95.00" }],
    });
  });

  it("keeps independent inputs and ids for multiple requirements on the same subject", async () => {
    const amountRequirement = {
      requirement_id: "req-amount",
      subject: "R-2",
      requirement: "Confirm the amount for R-2.",
      answer: null,
    };
    const dateRequirement = {
      requirement_id: "req-date",
      subject: "R-2",
      requirement: "Confirm the date for R-2.",
      answer: null,
    };
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/clarify")) {
        return { data: fullClarification() };
      }
      return { data: openClarification([amountRequirement, dateRequirement]) };
    });

    await openAndAssess();
    const amountInput = screen.getByLabelText("Clarification answer R-2: Confirm the amount for R-2.");
    const dateInput = screen.getByLabelText("Clarification answer R-2: Confirm the date for R-2.");
    expect(amountInput).not.toBe(dateInput);
    expect(screen.getByTestId("capability-clarification-req-amount")).toBe(amountInput);
    expect(screen.getByTestId("capability-clarification-req-date")).toBe(dateInput);

    fireEvent.change(amountInput, { target: { value: "95.00" } });
    fireEvent.change(dateInput, { target: { value: "2026-01-02" } });
    fireEvent.click(screen.getByTestId("capability-clarification-submit"));

    await waitFor(() =>
      expect(screen.getByText(/Authorized assessment/i)).toBeInTheDocument());
    expect(clarificationCalls()[0][1]).toEqual({
      answers: [
        { requirement_id: "req-amount", subject: "R-2", answer: "95.00" },
        { requirement_id: "req-date", subject: "R-2", answer: "2026-01-02" },
      ],
    });
  });

  it("keeps the execution after partial success and submits only the remaining answered item", async () => {
    const amountRequirement = {
      requirement_id: "req-amount",
      subject: "R-2",
      requirement: "Confirm the amount for R-2.",
      answer: null,
    };
    const dateRequirement = {
      requirement_id: "req-date",
      subject: "R-2",
      requirement: "Confirm the date for R-2.",
      answer: null,
    };
    let clarifyCount = 0;
    (apiClient.post as jest.Mock).mockImplementation(async (url: string) => {
      if (String(url).endsWith("/clarify")) {
        clarifyCount += 1;
        if (clarifyCount === 1) {
          return {
            data: {
              success: true,
              canvas_id: "canvas-1",
              state: "open",
              clarification: {
                state: "open",
                open_count: 1,
                execution_id: "exec-1",
                requirements: [{ ...amountRequirement, answer: "95.00" }, dateRequirement],
              },
              ready_to_resume: false,
            },
          };
        }
        return { data: fullClarification() };
      }
      return { data: openClarification([amountRequirement, dateRequirement]) };
    });

    await openAndAssess();
    fireEvent.change(
      screen.getByLabelText("Clarification answer R-2: Confirm the amount for R-2."),
      { target: { value: "95.00" } },
    );
    fireEvent.click(screen.getByTestId("capability-clarification-submit"));

    await waitFor(() =>
      expect(screen.getByTestId("capability-clarification-progress"))
        .toHaveTextContent("Saved progress: 1 answer accepted. 1 clarification question still open."));
    expect(screen.getByTestId("capability-assessment-state")).toBeInTheDocument();
    expect(screen.getByTestId("capability-assess-approve")).toBeInTheDocument();
    expect(screen.queryByLabelText("Clarification answer R-2: Confirm the amount for R-2.")).not.toBeInTheDocument();

    fireEvent.change(
      screen.getByLabelText("Clarification answer R-2: Confirm the date for R-2."),
      { target: { value: "2026-01-02" } },
    );
    fireEvent.click(screen.getByTestId("capability-clarification-submit"));

    await waitFor(() =>
      expect(screen.getByText(/Authorized assessment/i)).toBeInTheDocument());
    const calls = clarificationCalls();
    expect(calls[0][0]).toContain("/assess/exec-1/clarify");
    expect(calls[0][1]).toEqual({
      answers: [{ requirement_id: "req-amount", subject: "R-2", answer: "95.00" }],
    });
    expect(calls[1][0]).toContain("/assess/exec-1/clarify");
    expect(calls[1][1]).toEqual({
      answers: [{ requirement_id: "req-date", subject: "R-2", answer: "2026-01-02" }],
    });
  });
});
