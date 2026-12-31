import React from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import EmailThreadFactPreview from "../EmailThreadFactPreview";
import type { EmailFactSuggestion } from "../EmailFactSuggestions";
import {
  getConversationEvidence,
  previewEmailFactSuggestions,
  type ConversationEvidence,
  type EmailFactSuggestionPreviewResult,
} from "@/lib/conversation-learning-api";

jest.mock("@/lib/conversation-learning-api", () => ({
  getConversationEvidence: jest.fn(),
  previewEmailFactSuggestions: jest.fn(),
}));

const getEvidence = jest.mocked(getConversationEvidence);
const previewSuggestions = jest.mocked(previewEmailFactSuggestions);

const suggestion: EmailFactSuggestion = {
  classification: "observed_fact",
  statement: "The customer prefers delivery on Fridays.",
  scope: "Acme",
  citations: [
    {
      message_id: "message-1",
      revision: "rev-1",
      sent_at: "2026-01-05T10:00:00Z",
      excerpt: "Fridays work best for delivery.",
    },
  ],
};

const defaultProps = {
  threadId: "thread-1",
  selectedAgentId: "agent-1",
  viewerId: "viewer-1",
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function preview(props = defaultProps) {
  return render(<EmailThreadFactPreview {...props} />);
}

beforeEach(() => {
  jest.resetAllMocks();
});

afterEach(() => {
  cleanup();
});

describe("EmailThreadFactPreview", () => {
  it("only requests evidence and suggestions after the button is clicked", async () => {
    getEvidence.mockResolvedValue({ source_revision: "rev-1" });
    previewSuggestions.mockResolvedValue({
      available: true,
      source_revision: "rev-1",
      suggestions: [suggestion],
    });
    preview();

    expect(getEvidence).not.toHaveBeenCalled();
    expect(previewSuggestions).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("email-fact-suggestions-button"));
    await waitFor(() => {
      expect(screen.getByTestId("email-fact-suggestion-0")).toBeTruthy();
    });

    expect(getEvidence).toHaveBeenCalledTimes(1);
    expect(getEvidence).toHaveBeenCalledWith("thread-1", "email");
    expect(previewSuggestions).toHaveBeenCalledTimes(1);
    expect(previewSuggestions).toHaveBeenCalledWith({
      agent_id: "agent-1",
      thread_id: "thread-1",
      source_revision: "rev-1",
    });
    expect(Object.keys(previewSuggestions.mock.calls[0][0]).sort()).toEqual([
      "agent_id",
      "source_revision",
      "thread_id",
    ]);
    expect(screen.getByTestId("email-fact-statement-0").textContent).toContain(
      "Fridays"
    );
  });

  it("guards against double calls across both awaits", async () => {
    const evidence = deferred<ConversationEvidence>();
    const result = deferred<EmailFactSuggestionPreviewResult>();
    getEvidence.mockReturnValue(evidence.promise);
    previewSuggestions.mockReturnValue(result.promise);
    preview();

    const button = screen.getByTestId("email-fact-suggestions-button");
    fireEvent.click(button);
    fireEvent.click(button);
    expect(getEvidence).toHaveBeenCalledTimes(1);

    await act(async () => {
      evidence.resolve({ source_revision: "rev-1" });
      await evidence.promise;
    });
    await waitFor(() => {
      expect(previewSuggestions).toHaveBeenCalledTimes(1);
    });
    fireEvent.click(button);
    expect(previewSuggestions).toHaveBeenCalledTimes(1);

    await act(async () => {
      result.resolve({
        available: true,
        source_revision: "rev-1",
        suggestions: [suggestion],
      });
      await result.promise;
    });
    await waitFor(() => {
      expect(screen.getByTestId("email-fact-suggestion-0")).toBeTruthy();
    });
  });

  it("does not show suggestions for a mismatched revision", async () => {
    getEvidence.mockResolvedValue({ source_revision: "rev-1" });
    previewSuggestions.mockResolvedValue({
      available: true,
      source_revision: "rev-2",
      suggestions: [suggestion],
    });
    preview();

    fireEvent.click(screen.getByTestId("email-fact-suggestions-button"));
    const alert = await screen.findByTestId("email-fact-suggestions-error");
    expect(alert.textContent).toMatch(/changed/i);
    expect(screen.queryByTestId("email-fact-suggestions-results")).toBeNull();
    expect(screen.queryByTestId("email-fact-suggestion-0")).toBeNull();
  });

  it("ignores a late evidence response after unmount", async () => {
    const evidence = deferred<ConversationEvidence>();
    getEvidence.mockReturnValue(evidence.promise);
    const { unmount } = preview();

    fireEvent.click(screen.getByTestId("email-fact-suggestions-button"));
    unmount();
    await act(async () => {
      evidence.resolve({ source_revision: "rev-1" });
      await evidence.promise;
    });
    expect(previewSuggestions).not.toHaveBeenCalled();
  });

  it("ignores a late preview response after unmount", async () => {
    const result = deferred<EmailFactSuggestionPreviewResult>();
    getEvidence.mockResolvedValue({ source_revision: "rev-1" });
    previewSuggestions.mockReturnValue(result.promise);
    const { unmount } = preview();

    fireEvent.click(screen.getByTestId("email-fact-suggestions-button"));
    await waitFor(() => {
      expect(previewSuggestions).toHaveBeenCalledTimes(1);
    });
    unmount();
    await act(async () => {
      result.resolve({
        available: true,
        source_revision: "rev-1",
        suggestions: [suggestion],
      });
      await result.promise;
    });
    expect(screen.queryByTestId("email-fact-suggestion-0")).toBeNull();
  });

  it("ignores a late response after the identity changes", async () => {
    const evidence = deferred<ConversationEvidence>();
    getEvidence.mockReturnValue(evidence.promise);
    const { rerender } = preview();

    fireEvent.click(screen.getByTestId("email-fact-suggestions-button"));
    rerender(
      <EmailThreadFactPreview {...defaultProps} selectedAgentId="agent-2" />
    );
    await act(async () => {
      evidence.resolve({ source_revision: "rev-1" });
      await evidence.promise;
    });
    expect(previewSuggestions).not.toHaveBeenCalled();
    expect(screen.queryByTestId("email-fact-suggestions-pending")).toBeNull();

    const result = deferred<EmailFactSuggestionPreviewResult>();
    getEvidence.mockResolvedValue({ source_revision: "rev-1" });
    previewSuggestions.mockReturnValue(result.promise);
    fireEvent.click(screen.getByTestId("email-fact-suggestions-button"));
    await waitFor(() => {
      expect(previewSuggestions).toHaveBeenCalledTimes(1);
    });
    expect(previewSuggestions).toHaveBeenCalledWith({
      agent_id: "agent-2",
      thread_id: "thread-1",
      source_revision: "rev-1",
    });
    rerender(
      <EmailThreadFactPreview
        {...defaultProps}
        selectedAgentId="agent-2"
        viewerId="viewer-2"
      />
    );
    await act(async () => {
      result.resolve({
        available: true,
        source_revision: "rev-1",
        suggestions: [suggestion],
      });
      await result.promise;
    });
    expect(screen.queryByTestId("email-fact-suggestion-0")).toBeNull();
    expect(screen.queryByTestId("email-fact-suggestions-pending")).toBeNull();
  });

  it("shows an evidence failure without requesting suggestions", async () => {
    getEvidence.mockRejectedValue(new Error("evidence unavailable"));
    preview();

    fireEvent.click(screen.getByTestId("email-fact-suggestions-button"));
    const alert = await screen.findByTestId("email-fact-suggestions-error");
    expect(alert.textContent).toContain("Could not suggest facts from this email thread.");
    expect(previewSuggestions).not.toHaveBeenCalled();
  });

  it("requires a source revision before requesting suggestions", async () => {
    getEvidence.mockResolvedValue({ messages: [] });
    preview();

    fireEvent.click(screen.getByTestId("email-fact-suggestions-button"));
    const alert = await screen.findByTestId("email-fact-suggestions-error");
    expect(alert.textContent).toMatch(/revision/i);
    expect(previewSuggestions).not.toHaveBeenCalled();
  });

  it("shows a preview failure without results", async () => {
    getEvidence.mockResolvedValue({ source_revision: "rev-1" });
    previewSuggestions.mockRejectedValue(new Error("preview unavailable"));
    preview();

    fireEvent.click(screen.getByTestId("email-fact-suggestions-button"));
    const alert = await screen.findByTestId("email-fact-suggestions-error");
    expect(alert.textContent).toContain("Could not suggest facts from this email thread.");
    expect(screen.queryByTestId("email-fact-suggestions-results")).toBeNull();
  });
});
