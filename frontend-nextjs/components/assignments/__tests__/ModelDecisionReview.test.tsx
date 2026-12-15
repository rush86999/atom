import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import ModelDecisionReview from "@/components/assignments/ModelDecisionReview";
import {
  getModelReview,
  submitModelReview,
  type ModelReviewHistoryEntry,
  type ModelReviewResponse,
} from "@/lib/assignment-api";

jest.mock("@/lib/assignment-api", () => ({
  getModelReview: jest.fn(),
  submitModelReview: jest.fn(),
}));

const getReview = getModelReview as jest.MockedFunction<typeof getModelReview>;
const submitReview = submitModelReview as jest.MockedFunction<
  typeof submitModelReview
>;

const props = {
  runId: "run/1",
  attemptId: "attempt-1",
  generationId: "generation-1",
};

const flagEntry: ModelReviewHistoryEntry = {
  reviewer_id: "reviewer-1",
  at: "2026-12-15T10:00:00Z",
  reason: "Model ignored the rubric.",
  action: "flag",
  revision: 3,
};

const review = (
  revision: number,
  history: ModelReviewHistoryEntry[],
): ModelReviewResponse => ({ revision, history });

function openReview() {
  fireEvent.click(screen.getByRole("button", { name: "Review decision" }));
}

beforeEach(() => {
  jest.resetAllMocks();
});

const malformedGetReceipts: Array<[string, unknown]> = [
  ["a null reply", null],
  ["an undefined reply", undefined],
  ["a missing revision", { history: [] }],
  ["a non-numeric revision", { revision: "1", history: [] }],
  ["a negative revision", { revision: -1, history: [] }],
  ["a fractional revision", { revision: 1.5, history: [] }],
  ["a missing history", { revision: 1 }],
  ["a non-array history", { revision: 1, history: "none" }],
  ["a non-object history entry", { revision: 1, history: ["flag"] }],
  [
    "an unknown action",
    { revision: 1, history: [{ ...flagEntry, action: "approve" }] },
  ],
  [
    "an invalid entry revision",
    { revision: 1, history: [{ ...flagEntry, revision: -3 }] },
  ],
  [
    "a fractional entry revision",
    { revision: 1, history: [{ ...flagEntry, revision: 1.5 }] },
  ],
  [
    "a non-string reviewer id",
    { revision: 1, history: [{ ...flagEntry, reviewer_id: 7 }] },
  ],
  [
    "a non-string timestamp",
    { revision: 1, history: [{ ...flagEntry, at: null }] },
  ],
  [
    "a non-string reason",
    { revision: 1, history: [{ ...flagEntry, reason: ["wrong"] }] },
  ],
];

const acceptedReason = "Model ignored the rubric.";
const acceptedEntry: ModelReviewHistoryEntry = {
  reviewer_id: "reviewer-1",
  at: "2026-12-15T10:00:00Z",
  reason: acceptedReason,
  action: "flag",
  revision: 2,
};

const mismatchedSubmitReceipts: Array<[string, unknown]> = [
  ["a null reply", null],
  ["an undefined reply", undefined],
  ["a missing revision", { history: [acceptedEntry] }],
  ["a non-numeric revision", { revision: "2", history: [acceptedEntry] }],
  ["a negative revision", review(-1, [acceptedEntry])],
  ["a fractional revision", review(2.5, [acceptedEntry])],
  ["a missing history", { revision: 2 }],
  ["a non-array history", { revision: 2, history: { 0: acceptedEntry } }],
  [
    "a malformed latest entry",
    { revision: 2, history: [{ ...acceptedEntry, at: 12 }] },
  ],
  [
    "an earlier malformed history entry",
    {
      revision: 2,
      history: [
        { ...acceptedEntry, revision: 1, reviewer_id: null },
        acceptedEntry,
      ],
    },
  ],
  ["an empty history", review(2, [])],
  [
    "an unknown latest action",
    { revision: 2, history: [{ ...acceptedEntry, action: "approve" }] },
  ],
  [
    "a different latest action",
    review(2, [{ ...acceptedEntry, action: "withdraw" }]),
  ],
  [
    "a different latest reason",
    review(2, [{ ...acceptedEntry, reason: "A different reason." }]),
  ],
  [
    "a latest reason with extra whitespace",
    review(2, [{ ...acceptedEntry, reason: `${acceptedReason} ` }]),
  ],
  ["the previous entry revision", review(1, [{ ...acceptedEntry, revision: 1 }])],
  ["a future entry revision", review(4, [{ ...acceptedEntry, revision: 4 }])],
  ["a mismatched receipt revision", review(3, [acceptedEntry])],
  ["a stale latest entry", review(2, [acceptedEntry, flagEntry])],
  [
    "an older latest entry",
    review(2, [
      acceptedEntry,
      { ...acceptedEntry, revision: 1, reason: "Earlier flag" },
    ]),
  ],
];

test("loads only when opened and reloads explicitly after a failed GET", async () => {
  getReview
    .mockRejectedValueOnce(new Error("Network down"))
    .mockResolvedValueOnce(review(3, [flagEntry]));

  render(<ModelDecisionReview {...props} />);
  expect(getReview).not.toHaveBeenCalled();

  openReview();
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("Network down");
  expect(getReview).toHaveBeenCalledTimes(1);
  expect(getReview).toHaveBeenCalledWith("run/1", "attempt-1", "generation-1");
  expect(screen.queryByText(flagEntry.reason)).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Reload review" }));

  expect(await screen.findByText(flagEntry.reason)).toBeTruthy();
  expect(getReview).toHaveBeenCalledTimes(2);
  expect(screen.getByText(/reviewer-1/)).toBeTruthy();
  expect(screen.getByText(flagEntry.at)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Withdraw flag" })).toBeTruthy();
});

test("flags a model error once without optimistic confirmation, then shows server history", async () => {
  getReview.mockResolvedValueOnce(review(1, []));
  let finish: (value: ModelReviewResponse) => void = () => {};
  submitReview.mockImplementationOnce(
    () =>
      new Promise<ModelReviewResponse>((resolve) => {
        finish = resolve;
      }),
  );

  render(<ModelDecisionReview {...props} />);
  openReview();

  const reasonInput = (await screen.findByLabelText(
    "Reason",
  )) as HTMLTextAreaElement;
  const toggleButton = screen.getByRole("button", {
    name: "Hide review",
  }) as HTMLButtonElement;
  expect(screen.getByText("No prior decisions.")).toBeTruthy();
  fireEvent.change(reasonInput, {
    target: { value: "  Model ignored the rubric.  " },
  });

  const flagButton = screen.getByRole("button", {
    name: "Flag model error",
  }) as HTMLButtonElement;
  fireEvent.click(flagButton);
  expect(flagButton.disabled).toBe(true);
  expect(toggleButton.disabled).toBe(true);
  expect(reasonInput.disabled).toBe(true);
  fireEvent.click(toggleButton);
  expect(screen.getByLabelText("Reason")).toBeTruthy();
  fireEvent.click(flagButton);
  expect(submitReview).toHaveBeenCalledTimes(1);
  expect(submitReview).toHaveBeenCalledWith("run/1", {
    attempt_id: "attempt-1",
    generation_id: "generation-1",
    expected_revision: 1,
    action: "flag",
    reason: "Model ignored the rubric.",
  });
  expect(screen.queryByText("Model error flagged.")).toBeNull();
  expect(screen.getByText("No prior decisions.")).toBeTruthy();

  const serverEntry = { ...flagEntry, revision: 2 };
  await act(async () => {
    finish(review(2, [serverEntry]));
  });

  expect(screen.getByText("Model error flagged.")).toBeTruthy();
  expect(screen.getByText(serverEntry.reason)).toBeTruthy();
  expect(screen.getByText(/reviewer-1/)).toBeTruthy();
  expect(toggleButton.disabled).toBe(false);
  expect(reasonInput.disabled).toBe(false);
  expect(reasonInput.value).toBe("");
  const withdrawButton = screen.getByRole("button", {
    name: "Withdraw flag",
  }) as HTMLButtonElement;
  expect(withdrawButton.disabled).toBe(true);
  fireEvent.change(reasonInput, {
    target: { value: "Confirmed the model followed the rubric." },
  });
  expect(withdrawButton.disabled).toBe(false);
});

test("withdraws according to the latest history entry and uses the server revision", async () => {
  const history: ModelReviewHistoryEntry[] = [
    {
      reviewer_id: "reviewer-1",
      at: "2026-12-15T09:00:00Z",
      reason: "First flag",
      action: "flag",
      revision: 1,
    },
    {
      reviewer_id: "reviewer-2",
      at: "2026-12-15T09:30:00Z",
      reason: "Reviewed the trace",
      action: "withdraw",
      revision: 2,
    },
    {
      reviewer_id: "reviewer-3",
      at: "2026-12-15T10:00:00Z",
      reason: "Still wrong",
      action: "flag",
      revision: 3,
    },
  ];
  const withdrawal: ModelReviewHistoryEntry = {
    reviewer_id: "reviewer-4",
    at: "2026-12-15T11:00:00Z",
    reason: "Confirmed the model was correct.",
    action: "withdraw",
    revision: 6,
  };
  getReview.mockResolvedValueOnce(review(5, history));
  submitReview.mockResolvedValueOnce(review(6, [...history, withdrawal]));

  render(<ModelDecisionReview {...props} />);
  openReview();

  expect(await screen.findByText("First flag")).toBeTruthy();
  expect(screen.getByText("Reviewed the trace")).toBeTruthy();
  expect(screen.getByText("Still wrong")).toBeTruthy();
  expect(screen.getByText(/reviewer-2/)).toBeTruthy();
  expect(screen.getByText("2026-12-15T09:30:00Z")).toBeTruthy();
  expect(screen.getAllByText("Flagged model error")).toHaveLength(2);
  expect(screen.getByText("Withdrawn flag")).toBeTruthy();

  fireEvent.change(screen.getByLabelText("Reason"), {
    target: { value: "  Confirmed the model was correct.  " },
  });
  fireEvent.click(screen.getByRole("button", { name: "Withdraw flag" }));

  expect(await screen.findByText("Flag withdrawn.")).toBeTruthy();
  expect(submitReview).toHaveBeenCalledWith("run/1", {
    attempt_id: "attempt-1",
    generation_id: "generation-1",
    expected_revision: 5,
    action: "withdraw",
    reason: "Confirmed the model was correct.",
  });
  expect(screen.getByText("Confirmed the model was correct.")).toBeTruthy();
  expect(screen.getByText(/reviewer-4/)).toBeTruthy();
  const reasonInput = screen.getByLabelText("Reason") as HTMLTextAreaElement;
  expect(reasonInput.value).toBe("");
  const flagButton = screen.getByRole("button", {
    name: "Flag model error",
  }) as HTMLButtonElement;
  expect(flagButton.disabled).toBe(true);
  fireEvent.change(reasonInput, {
    target: { value: "The model failed again on the next attempt." },
  });
  expect(flagButton.disabled).toBe(false);
});

test("handles a failed POST with an explicit reload, no optimistic change, and clears the stale reason", async () => {
  const currentEntry: ModelReviewHistoryEntry = {
    reviewer_id: "reviewer-2",
    at: "2026-12-15T11:30:00Z",
    reason: "Flag withdrawn after stale check",
    action: "withdraw",
    revision: 4,
  };
  getReview
    .mockResolvedValueOnce(review(3, [flagEntry]))
    .mockResolvedValueOnce(review(4, [flagEntry, currentEntry]));
  submitReview.mockRejectedValueOnce(
    Object.assign(new Error("Request failed"), { response: { status: 409 } }),
  );

  render(<ModelDecisionReview {...props} />);
  openReview();
  await screen.findByText(flagEntry.reason);

  fireEvent.change(screen.getByLabelText("Reason"), {
    target: { value: "The model actually followed the rubric." },
  });
  fireEvent.click(screen.getByRole("button", { name: "Withdraw flag" }));

  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("stale");
  expect(screen.getByText(flagEntry.reason)).toBeTruthy();
  expect(screen.queryByText("Flag withdrawn.")).toBeNull();
  expect(screen.queryByText(currentEntry.reason)).toBeNull();
  const blocked = screen.getByRole("button", {
    name: "Withdraw flag",
  }) as HTMLButtonElement;
  expect(blocked.disabled).toBe(true);
  fireEvent.click(blocked);
  expect(submitReview).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole("button", { name: "Reload review" }));

  expect(await screen.findByText(currentEntry.reason)).toBeTruthy();
  expect(getReview).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("alert")).toBeNull();
  const reasonInput = screen.getByLabelText("Reason") as HTMLTextAreaElement;
  expect(reasonInput.value).toBe("");
  const flagButton = screen.getByRole("button", {
    name: "Flag model error",
  }) as HTMLButtonElement;
  expect(flagButton.disabled).toBe(true);
  fireEvent.change(reasonInput, {
    target: { value: "Fresh reason for the opposite action." },
  });
  expect(flagButton.disabled).toBe(false);
});

for (const [label, malformed] of malformedGetReceipts) {
  test(`rejects a GET receipt with ${label} and offers reload`, async () => {
    getReview
      .mockResolvedValueOnce(malformed as ModelReviewResponse)
      .mockResolvedValueOnce(review(3, [flagEntry]));

    render(<ModelDecisionReview {...props} />);
    openReview();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Reload");
    expect(screen.queryByText(flagEntry.reason)).toBeNull();
    expect(screen.queryByLabelText("Reason")).toBeNull();
    expect(getReview).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Reload review" }));

    expect(await screen.findByText(flagEntry.reason)).toBeTruthy();
    expect(getReview).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });
}

for (const [label, badReceipt] of mismatchedSubmitReceipts) {
  test(`rejects a submit receipt with ${label} and offers reload without confirmation`, async () => {
    const reloadedEntry: ModelReviewHistoryEntry = {
      ...acceptedEntry,
      reviewer_id: "reviewer-2",
    };
    getReview
      .mockResolvedValueOnce(review(1, []))
      .mockResolvedValueOnce(review(2, [reloadedEntry]));
    submitReview.mockResolvedValueOnce(badReceipt as ModelReviewResponse);

    render(<ModelDecisionReview {...props} />);
    openReview();

    const reasonInput = (await screen.findByLabelText(
      "Reason",
    )) as HTMLTextAreaElement;
    fireEvent.change(reasonInput, {
      target: { value: `  ${acceptedReason}  ` },
    });
    fireEvent.click(screen.getByRole("button", { name: "Flag model error" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Reload");
    expect(screen.queryByText("Model error flagged.")).toBeNull();
    expect(screen.getByText("No prior decisions.")).toBeTruthy();
    expect(screen.queryByText(reloadedEntry.reason, { selector: "p" })).toBeNull();
    expect(reasonInput.value).toBe(`  ${acceptedReason}  `);
    expect(
      (screen.getByRole("button", {
        name: "Flag model error",
      }) as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(
      (screen.getByRole("button", {
        name: "Reload review",
      }) as HTMLButtonElement).disabled,
    ).toBe(false);
    expect(submitReview).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Reload review" }));

    expect(await screen.findByText(reloadedEntry.reason)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(getReview).toHaveBeenCalledTimes(2);
    expect((screen.getByLabelText("Reason") as HTMLTextAreaElement).value).toBe(
      "",
    );
    expect(
      (screen.getByRole("button", {
        name: "Withdraw flag",
      }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });
}

test("makes no calls while collapsed and resets when remounted with a new key", async () => {
  getReview.mockResolvedValue(review(1, []));

  const { rerender } = render(
    <ModelDecisionReview key="run/1:attempt-1:generation-1" {...props} />,
  );
  openReview();
  await screen.findByLabelText("Reason");
  expect(getReview).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole("button", { name: "Hide review" }));
  expect(screen.queryByLabelText("Reason")).toBeNull();
  expect(getReview).toHaveBeenCalledTimes(1);

  rerender(
    <ModelDecisionReview
      key="run/2:attempt-2:generation-2"
      runId="run/2"
      attemptId="attempt-2"
      generationId="generation-2"
    />,
  );
  expect(screen.getByRole("button", { name: "Review decision" })).toBeTruthy();
  expect(screen.queryByLabelText("Reason")).toBeNull();
  expect(getReview).toHaveBeenCalledTimes(1);
});
