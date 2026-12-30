import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { CommunicationHistoryPreview } from "@/components/learning/CommunicationHistoryPreview";
import {
  listLearningEmployees,
  previewCommunicationHistory,
  type CommunicationHistoryPreviewReference,
  type CommunicationHistoryPreviewResult,
  type LearningEmployee,
} from "@/lib/conversation-learning-api";
import { apiClient } from "@/lib/api-client";

jest.mock("@/lib/api-client", () => ({
  apiClient: {
    get: jest.fn(),
    post: jest.fn(),
  },
}));

jest.mock("@/lib/conversation-learning-api", () => {
  const actual = jest.requireActual(
    "@/lib/conversation-learning-api"
  ) as Record<string, unknown>;
  return {
    ...actual,
    listLearningEmployees: jest.fn(),
    previewCommunicationHistory: jest.fn(),
  };
});

const mockedListEmployees = listLearningEmployees as jest.MockedFunction<
  typeof listLearningEmployees
>;
const mockedPreview = previewCommunicationHistory as jest.MockedFunction<
  typeof previewCommunicationHistory
>;
const mockedPost = apiClient.post as unknown as jest.Mock;
const actualApi = jest.requireActual(
  "@/lib/conversation-learning-api"
) as typeof import("@/lib/conversation-learning-api");

const employees: LearningEmployee[] = [
  {
    id: "emp-alice",
    name: "Alice Agent",
    status: "active",
    category: "sales",
    role: "agent",
  },
  {
    id: "emp-bob",
    name: "Bob Agent",
    status: "active",
    category: "support",
    role: "agent",
  },
];

const referenceFixtures: CommunicationHistoryPreviewReference[] = [
  {
    message_id: "msg-secret-1",
    revision: "rev-1",
    thread_id: "thread-secret-1",
    sent_at: "2026-01-15T10:00:00Z",
    greeting: "Hi Dana,",
  },
  {
    message_id: "msg-secret-2",
    revision: "rev-2",
    thread_id: "thread-secret-2",
    sent_at: "2026-02-02T09:30:00Z",
    greeting: "Hi Dana,",
  },
  {
    message_id: "msg-secret-3",
    revision: "rev-3",
    thread_id: "thread-secret-3",
    sent_at: "2026-03-10T14:15:00Z",
    greeting: "Hi Dana,",
  },
  {
    message_id: "msg-secret-4",
    revision: "rev-4",
    thread_id: "thread-secret-4",
    sent_at: "2026-04-20T16:45:00Z",
    greeting: "Hi Dana,",
  },
];

function makeReferences(
  greeting: string,
  count = 3,
  prefix = "evidence"
): CommunicationHistoryPreviewReference[] {
  return Array.from({ length: count }, (_, index) => ({
    message_id: `${prefix}-msg-${index + 1}`,
    revision: `${prefix}-rev-${index + 1}`,
    thread_id: `${prefix}-thread-${index + 1}`,
    sent_at: `2026-0${index + 1}-15T10:00:00Z`,
    greeting,
  }));
}

const invalidEvidenceOverrides: Array<
  [string, Partial<CommunicationHistoryPreviewResult>]
> = [
  [
    "fewer than three claimed conversations",
    {
      independent_count: 2,
      supporting_references: makeReferences("Hi Dana,", 2),
    },
  ],
  [
    "missing evidence for a claimed conversation",
    {
      independent_count: 4,
      supporting_references: makeReferences("Hi Dana,", 3),
    },
  ],
  [
    "duplicate conversation evidence",
    {
      independent_count: 3,
      supporting_references: makeReferences("Hi Dana,", 3).map((ref, index) =>
        index === 1 ? { ...ref, thread_id: "evidence-thread-1" } : ref
      ),
    },
  ],
  [
    "a blank source revision",
    {
      independent_count: 3,
      source_revision: "   ",
      supporting_references: makeReferences("Hi Dana,", 3),
    },
  ],
  [
    "evidence with a missing message id",
    {
      independent_count: 3,
      supporting_references: makeReferences("Hi Dana,", 3).map((ref, index) =>
        index === 0 ? { ...ref, message_id: " " } : ref
      ),
    },
  ],
  [
    "evidence with a missing revision",
    {
      independent_count: 3,
      supporting_references: makeReferences("Hi Dana,", 3).map((ref, index) =>
        index === 1 ? { ...ref, revision: "" } : ref
      ),
    },
  ],
  [
    "evidence with a missing thread id",
    {
      independent_count: 3,
      supporting_references: makeReferences("Hi Dana,", 3).map((ref, index) =>
        index === 2 ? { ...ref, thread_id: " " } : ref
      ),
    },
  ],
  [
    "evidence with a missing sent time",
    {
      independent_count: 3,
      supporting_references: makeReferences("Hi Dana,", 3).map((ref, index) =>
        index === 0 ? { ...ref, sent_at: "" } : ref
      ),
    },
  ],
  [
    "evidence whose greeting does not match the suggestion",
    {
      independent_count: 3,
      supporting_references: makeReferences("Hi Dana,", 3).map((ref, index) =>
        index === 2 ? { ...ref, greeting: "Hi Someone Else," } : ref
      ),
    },
  ],
];

const eligibleResponse: CommunicationHistoryPreviewResult & { raw_body?: string } = {
  available: true,
  format_spec: { greeting: "Hi Dana," },
  recipient: "dana@example.com",
  independent_count: 4,
  source_revision: "rev-secret",
  supporting_references: referenceFixtures,
  raw_body: "RAW BODY THAT MUST NOT APPEAR",
};

const UNAVAILABLE_COPY =
  "No consistent greeting suggestion is available for this recipient yet.";
const DISCLOSURE_NAME = "Check my Outlook greeting style";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function toggleButton() {
  return screen.getByRole("button", { name: DISCLOSURE_NAME });
}

async function openPreview() {
  fireEvent.click(toggleButton());
  await screen.findByTestId("history-preview-employee");
}

function chooseEmployee(id = "emp-alice") {
  fireEvent.change(screen.getByTestId("history-preview-employee"), {
    target: { value: id },
  });
}

function typeRecipient(value: string) {
  fireEvent.change(screen.getByTestId("history-preview-recipient"), {
    target: { value },
  });
}

function submitButton() {
  return screen.getByTestId("history-preview-submit") as HTMLButtonElement;
}

function submit() {
  fireEvent.click(submitButton());
}

beforeEach(() => {
  jest.resetAllMocks();
  mockedListEmployees.mockResolvedValue(employees);
  mockedPost.mockResolvedValue({ data: { available: false } });
});

afterEach(() => {
  jest.restoreAllMocks();
});

describe("CommunicationHistoryPreview", () => {
  it("renders nothing without a verified viewer", () => {
    const { container } = render(<CommunicationHistoryPreview viewerId="" />);
    expect(container.firstChild).toBeNull();
    expect(mockedListEmployees).not.toHaveBeenCalled();
    expect(mockedPreview).not.toHaveBeenCalled();
  });

  it("starts collapsed, explains the read-only check, and lazy-loads employees only when opened", async () => {
    render(<CommunicationHistoryPreview viewerId="viewer-1" />);

    expect(toggleButton().getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText(/recent sent messages to one recipient/i)).toBeNull();
    expect(mockedListEmployees).not.toHaveBeenCalled();
    expect(mockedPreview).not.toHaveBeenCalled();

    fireEvent.click(toggleButton());

    expect(toggleButton().getAttribute("aria-expanded")).toBe("true");
    expect(mockedListEmployees).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Loading employees…")).toBeTruthy();
    expect(
      screen.getByText(
        "Read-only check of your recent sent messages to one recipient. No email is sent, and no lesson is saved."
      )
    ).toBeTruthy();

    await screen.findByTestId("history-preview-employee");
    expect(screen.getByRole("option", { name: "Alice Agent" })).toBeTruthy();
    expect(screen.getByRole("option", { name: "Bob Agent" })).toBeTruthy();
    expect(mockedPreview).not.toHaveBeenCalled();

    fireEvent.click(toggleButton()); // close
    expect(toggleButton().getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByTestId("history-preview-employee")).toBeNull();

    fireEvent.click(toggleButton()); // reopen uses the lazy-loaded list
    expect(screen.getByTestId("history-preview-employee")).toBeTruthy();
    expect(mockedListEmployees).toHaveBeenCalledTimes(1);
  });

  it("requires an explicit employee, an exact recipient email, and button activation before requesting", async () => {
    render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();

    const select = screen.getByTestId("history-preview-employee") as HTMLSelectElement;
    expect(select.value).toBe("");
    expect(submitButton().disabled).toBe(true);

    chooseEmployee("emp-bob");
    expect(submitButton().disabled).toBe(true);

    typeRecipient("not-an-email");
    expect(submitButton().disabled).toBe(true);

    typeRecipient("dana@example.com");
    expect(mockedPreview).not.toHaveBeenCalled();
    expect(submitButton().disabled).toBe(false);

    mockedPreview.mockResolvedValueOnce({ available: false });
    typeRecipient("  dana@example.com  ");
    expect(mockedPreview).not.toHaveBeenCalled();
    submit();

    expect(mockedPreview).toHaveBeenCalledTimes(1);
    expect(mockedPreview).toHaveBeenCalledWith({
      agent_id: "emp-bob",
      recipient: "dana@example.com",
    });
    expect(await screen.findByText(UNAVAILABLE_COPY)).toBeTruthy();
  });

  it("shows an eligible greeting, its count and recipient, and reveals dated evidence only on demand without bodies or technical ids", async () => {
    mockedPreview.mockResolvedValueOnce(eligibleResponse);
    render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee();
    typeRecipient("dana@example.com");
    submit();

    expect(await screen.findByText("Suggested greeting")).toBeTruthy();
    expect(screen.getByText("“Hi Dana,”")).toBeTruthy();
    expect(screen.getByText("Seen in 4 independent sent messages.")).toBeTruthy();
    expect(screen.getByText("For dana@example.com only.")).toBeTruthy();

    // Evidence is not in the document until requested.
    expect(screen.queryByText("Jan 15, 2026")).toBeNull();
    expect(screen.queryByText("Feb 2, 2026")).toBeNull();
    const evidenceToggle = screen.getByRole("button", { name: "Show dated evidence" });
    expect(evidenceToggle.getAttribute("aria-expanded")).toBe("false");

    fireEvent.click(evidenceToggle);

    expect(evidenceToggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: "Hide dated evidence" })).toBeTruthy();
    expect(screen.getByText("Dated sent messages for dana@example.com:")).toBeTruthy();
    expect(screen.getByText("Jan 15, 2026")).toBeTruthy();
    expect(screen.getByText("Feb 2, 2026")).toBeTruthy();

    const visibleText = document.body.textContent || "";
    for (const hidden of [
      "RAW BODY THAT MUST NOT APPEAR",
      "msg-secret-1",
      "msg-secret-2",
      "msg-secret-3",
      "msg-secret-4",
      "thread-secret-1",
      "thread-secret-2",
      "thread-secret-3",
      "thread-secret-4",
      "rev-secret",
      "rev-1",
      "rev-2",
      "rev-3",
      "rev-4",
    ]) {
      expect(visibleText).not.toContain(hidden);
    }
    expect(visibleText.toLowerCase()).not.toContain("approved");

    fireEvent.click(screen.getByRole("button", { name: "Hide dated evidence" }));
    expect(screen.queryByText("Jan 15, 2026")).toBeNull();
    expect(screen.queryByText("Feb 2, 2026")).toBeNull();
  });

  it.each(invalidEvidenceOverrides)(
    "does not show a suggestion with %s",
    async (_label, override) => {
      mockedPreview.mockResolvedValueOnce({
        ...eligibleResponse,
        ...override,
      });
      render(<CommunicationHistoryPreview viewerId="viewer-1" />);
      await openPreview();
      chooseEmployee();
      typeRecipient("dana@example.com");
      submit();

      expect(await screen.findByText(UNAVAILABLE_COPY)).toBeTruthy();
      expect(screen.queryByText("Suggested greeting")).toBeNull();
      expect(screen.queryByText(/Hi Dana/)).toBeNull();
      expect(
        screen.queryByRole("button", { name: "Show dated evidence" })
      ).toBeNull();
    }
  );

  it("shows only a brief unavailable message when no consistent pattern is eligible", async () => {
    mockedPreview.mockResolvedValueOnce({
      available: false,
      reason: "Fewer than three consistent sent messages.",
      format_spec: { greeting: "Hi Ignored," },
      recipient: "dana@example.com",
      independent_count: 2,
      supporting_references: eligibleResponse.supporting_references,
    });
    render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee();
    typeRecipient("dana@example.com");
    submit();

    expect(await screen.findByText(UNAVAILABLE_COPY)).toBeTruthy();
    expect(screen.getByText("Fewer than three consistent sent messages.")).toBeTruthy();
    expect(screen.queryByText("Suggested greeting")).toBeNull();
    expect(screen.queryByText(/Hi Ignored/)).toBeNull();
    expect(screen.queryByText(/independent sent message/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Show dated evidence" })).toBeNull();
    expect(screen.queryByText("Jan 15, 2026")).toBeNull();
  });

  it("does not treat an available response without a greeting as an eligible suggestion", async () => {
    mockedPreview.mockResolvedValueOnce({
      available: true,
      recipient: "dana@example.com",
      independent_count: 3,
      supporting_references: eligibleResponse.supporting_references,
    });
    render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee();
    typeRecipient("dana@example.com");
    submit();

    expect(await screen.findByText(UNAVAILABLE_COPY)).toBeTruthy();
    expect(screen.queryByText("Suggested greeting")).toBeNull();
    expect(screen.queryByText(/independent sent message/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Show dated evidence" })).toBeNull();
  });

  it("ignores a suggestion scoped to a different recipient", async () => {
    mockedPreview.mockResolvedValueOnce({
      available: true,
      format_spec: { greeting: "Hi Someone Else," },
      recipient: "someone-else@example.com",
      independent_count: 3,
      supporting_references: eligibleResponse.supporting_references,
    });
    render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee();
    typeRecipient("dana@example.com");
    submit();

    expect(await screen.findByText(UNAVAILABLE_COPY)).toBeTruthy();
    expect(screen.queryByText(/Hi Someone Else/)).toBeNull();
    expect(screen.queryByText("Suggested greeting")).toBeNull();
    expect(screen.queryByRole("button", { name: "Show dated evidence" })).toBeNull();
  });

  it("prevents duplicate submissions while a request is in flight", async () => {
    const pending = deferred<CommunicationHistoryPreviewResult>();
    mockedPreview.mockReturnValueOnce(pending.promise);
    const { container } = render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee();
    typeRecipient("dana@example.com");

    const form = container.querySelector("form") as HTMLFormElement;
    fireEvent.submit(form);
    fireEvent.submit(form);
    fireEvent.click(submitButton());

    expect(mockedPreview).toHaveBeenCalledTimes(1);
    expect(submitButton().disabled).toBe(true);
    expect(submitButton().textContent).toBe("Checking…");

    await act(async () => {
      pending.resolve(eligibleResponse);
      await pending.promise;
    });

    expect(await screen.findByText("“Hi Dana,”")).toBeTruthy();
    expect(mockedPreview).toHaveBeenCalledTimes(1);
    expect(submitButton().disabled).toBe(false);
    expect(submitButton().textContent).toBe("Check greeting pattern");
  });

  it("discards stale results when the recipient or employee changes", async () => {
    const first = deferred<CommunicationHistoryPreviewResult>();
    const second = deferred<CommunicationHistoryPreviewResult>();
    mockedPreview
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);

    render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee("emp-alice");
    typeRecipient("dana@example.com");
    submit();

    // Editing the recipient while the request is pending discards its response.
    typeRecipient("erin@example.com");
    await act(async () => {
      first.resolve({
        available: true,
        recipient: "dana@example.com",
        independent_count: 3,
        format_spec: { greeting: "Hi Old," },
        source_revision: "rev-old",
        supporting_references: makeReferences("Hi Old,", 3, "old"),
      });
      await first.promise;
    });
    expect(screen.queryByText("“Hi Old,”")).toBeNull();
    expect(screen.queryByText("Suggested greeting")).toBeNull();

    submit();
    expect(mockedPreview).toHaveBeenCalledTimes(2);
    expect(mockedPreview).toHaveBeenLastCalledWith({
      agent_id: "emp-alice",
      recipient: "erin@example.com",
    });

    // Changing the employee discards the second in-flight request too.
    chooseEmployee("emp-bob");
    await act(async () => {
      second.resolve({
        available: true,
        recipient: "erin@example.com",
        independent_count: 3,
        format_spec: { greeting: "Hi Stale," },
        source_revision: "rev-stale",
        supporting_references: makeReferences("Hi Stale,", 3, "stale"),
      });
      await second.promise;
    });
    expect(screen.queryByText("“Hi Stale,”")).toBeNull();
    expect(screen.queryByText("Suggested greeting")).toBeNull();
  });

  it("clears a shown result as soon as the employee or recipient changes", async () => {
    mockedPreview.mockResolvedValue(eligibleResponse);
    render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee();
    typeRecipient("dana@example.com");
    submit();
    expect(await screen.findByText("“Hi Dana,”")).toBeTruthy();

    typeRecipient("erin@example.com");
    expect(screen.queryByText("“Hi Dana,”")).toBeNull();
    expect(screen.queryByText("Suggested greeting")).toBeNull();

    typeRecipient("dana@example.com");
    submit();
    expect(await screen.findByText("“Hi Dana,”")).toBeTruthy();

    chooseEmployee("emp-bob");
    expect(screen.queryByText("“Hi Dana,”")).toBeNull();
    expect(screen.queryByText("Suggested greeting")).toBeNull();
  });

  it("never lets an older response overwrite a newer one", async () => {
    const first = deferred<CommunicationHistoryPreviewResult>();
    const second = deferred<CommunicationHistoryPreviewResult>();
    mockedPreview
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);

    render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee();
    typeRecipient("dana@example.com");
    submit();

    typeRecipient("erin@example.com");
    submit();
    expect(mockedPreview).toHaveBeenCalledTimes(2);

    await act(async () => {
      second.resolve({
        available: true,
        recipient: "erin@example.com",
        independent_count: 3,
        format_spec: { greeting: "Hi New," },
        source_revision: "rev-new",
        supporting_references: makeReferences("Hi New,", 3, "new"),
      });
      await second.promise;
    });
    expect(await screen.findByText("“Hi New,”")).toBeTruthy();

    await act(async () => {
      first.resolve({
        available: true,
        recipient: "dana@example.com",
        independent_count: 3,
        format_spec: { greeting: "Hi Old," },
        source_revision: "rev-old",
        supporting_references: makeReferences("Hi Old,", 3, "old"),
      });
      await first.promise;
    });
    expect(screen.getByText("“Hi New,”")).toBeTruthy();
    expect(screen.queryByText("“Hi Old,”")).toBeNull();
  });

  it("discards results and in-flight responses when the disclosure is closed and reopened", async () => {
    mockedPreview.mockResolvedValueOnce(eligibleResponse);
    render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee();
    typeRecipient("dana@example.com");
    submit();
    expect(await screen.findByText("“Hi Dana,”")).toBeTruthy();

    fireEvent.click(toggleButton()); // close
    expect(screen.queryByText("“Hi Dana,”")).toBeNull();
    fireEvent.click(toggleButton()); // reopen
    expect(screen.queryByText("“Hi Dana,”")).toBeNull();
    expect((screen.getByTestId("history-preview-employee") as HTMLSelectElement).value).toBe("");
    expect((screen.getByTestId("history-preview-recipient") as HTMLInputElement).value).toBe("");
    expect(mockedPreview).toHaveBeenCalledTimes(1);

    const pending = deferred<CommunicationHistoryPreviewResult>();
    mockedPreview.mockReturnValueOnce(pending.promise);
    chooseEmployee();
    typeRecipient("dana@example.com");
    submit();

    fireEvent.click(toggleButton()); // close while in flight
    fireEvent.click(toggleButton()); // reopen while the old request is pending
    await act(async () => {
      pending.resolve({
        available: true,
        recipient: "dana@example.com",
        independent_count: 3,
        format_spec: { greeting: "Hi Stale," },
        source_revision: "rev-stale",
        supporting_references: makeReferences("Hi Stale,", 3, "stale"),
      });
      await pending.promise;
    });

    expect(screen.queryByText("“Hi Stale,”")).toBeNull();
    expect(screen.queryByText("Suggested greeting")).toBeNull();
    expect(submitButton().disabled).toBe(true);
  });

  it("ignores an in-flight response after unmount", async () => {
    const pending = deferred<CommunicationHistoryPreviewResult>();
    mockedPreview.mockReturnValueOnce(pending.promise);
    const consoleError = jest.spyOn(console, "error").mockImplementation(() => {});

    const { unmount } = render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee();
    typeRecipient("dana@example.com");
    submit();
    unmount();

    await act(async () => {
      pending.resolve({
        available: true,
        recipient: "dana@example.com",
        independent_count: 3,
        format_spec: { greeting: "Hi Gone," },
        source_revision: "rev-gone",
        supporting_references: makeReferences("Hi Gone,", 3, "gone"),
      });
      await pending.promise;
    });

    expect(consoleError).not.toHaveBeenCalled();
  });

  it("resets when the verified viewer changes", async () => {
    mockedPreview.mockResolvedValueOnce(eligibleResponse);
    const { rerender } = render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee();
    typeRecipient("dana@example.com");
    submit();
    expect(await screen.findByText("“Hi Dana,”")).toBeTruthy();

    rerender(<CommunicationHistoryPreview viewerId="viewer-2" />);

    expect(toggleButton().getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText("“Hi Dana,”")).toBeNull();
    expect(screen.queryByTestId("history-preview-employee")).toBeNull();

    await openPreview();
    expect(mockedListEmployees).toHaveBeenCalledTimes(2);
    expect(mockedPreview).toHaveBeenCalledTimes(1);
  });

  it("shows a plain error and allows a retry when the preview request fails", async () => {
    mockedPreview
      .mockRejectedValueOnce({
        response: { data: { detail: "Preview is temporarily unavailable." } },
      })
      .mockResolvedValueOnce(eligibleResponse);

    render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    await openPreview();
    chooseEmployee();
    typeRecipient("dana@example.com");
    submit();

    expect(await screen.findByText("Preview is temporarily unavailable.")).toBeTruthy();
    expect(screen.queryByText("Suggested greeting")).toBeNull();
    expect(submitButton().disabled).toBe(false);

    submit();
    expect(await screen.findByText("“Hi Dana,”")).toBeTruthy();
    expect(mockedPreview).toHaveBeenCalledTimes(2);
  });

  it("offers a retry when employees fail to load", async () => {
    mockedListEmployees
      .mockRejectedValueOnce(new Error("Network Error"))
      .mockResolvedValueOnce(employees);

    render(<CommunicationHistoryPreview viewerId="viewer-1" />);
    fireEvent.click(toggleButton());

    expect(await screen.findByText("Network Error")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByTestId("history-preview-employee")).toBeTruthy();
    expect(mockedListEmployees).toHaveBeenCalledTimes(2);
  });
});

describe("previewCommunicationHistory", () => {
  it("posts agent_id and recipient with an isolated timeout longer than the server deadline and without retries", async () => {
    mockedPost.mockResolvedValueOnce({ data: { available: true, recipient: "dana@example.com" } });

    const response = await actualApi.previewCommunicationHistory({
      agent_id: "emp-alice",
      recipient: "dana@example.com",
    });

    expect(mockedPost).toHaveBeenCalledTimes(1);
    expect(mockedPost).toHaveBeenCalledWith(
      "/api/conversation-learning/history-preview",
      { agent_id: "emp-alice", recipient: "dana@example.com" },
      { retry: false, timeout: 55_000 }
    );
    const requestConfig = mockedPost.mock.calls[0][2];
    expect(requestConfig.retry).toBe(false);
    expect(requestConfig.timeout).toBeGreaterThan(45_000);
    expect(requestConfig.timeout).toBeGreaterThan(10_000);
    expect(response).toEqual({ available: true, recipient: "dana@example.com" });
  });
});
