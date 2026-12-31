import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import "@testing-library/jest-dom";

import EmailFactSuggestions, {
  type EmailFactSuggestion,
} from "../EmailFactSuggestions";

function makeSuggestion(
  overrides: Partial<EmailFactSuggestion> = {}
): EmailFactSuggestion {
  return {
    classification: "standing_rule",
    statement: "Use the approved rates workbook for pricing.",
    scope: "Pricing requests in this thread",
    conflict_note: "The latest reply mentions a different pricing sheet.",
    citations: [
      {
        message_id: "msg-1",
        revision: "rev-3",
        sent_at: "2026-03-04T09:15:00Z",
        excerpt: "Always use the approved rates workbook for pricing.",
      },
    ],
    ...overrides,
  };
}

describe("EmailFactSuggestions", () => {
  it("does not request suggestions on mount and calls onSuggest once on click", () => {
    const onSuggest = jest.fn();

    render(
      <EmailFactSuggestions
        ready
        pending={false}
        suggestions={null}
        onSuggest={onSuggest}
      />
    );

    const button = screen.getByRole("button", {
      name: "Suggest facts from this email thread",
    });
    expect(button).toBeEnabled();
    expect(screen.getByTestId("email-fact-suggestions-note")).toHaveTextContent(
      "Selecting the button sends authorized excerpts from this thread to the configured model for a preview. Nothing is saved."
    );
    expect(onSuggest).not.toHaveBeenCalled();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(
      screen.queryByTestId("email-fact-suggestions-results")
    ).not.toBeInTheDocument();
    expect(
      screen.queryByTestId("email-fact-suggestions-empty")
    ).not.toBeInTheDocument();

    fireEvent.click(button);

    expect(onSuggest).toHaveBeenCalledTimes(1);
  });

  it("disables the button and announces pending feedback", () => {
    const onSuggest = jest.fn();

    render(
      <EmailFactSuggestions
        ready
        pending
        suggestions={null}
        onSuggest={onSuggest}
      />
    );

    expect(
      screen.getByRole("button", { name: "Suggest facts from this email thread" })
    ).toBeDisabled();
    const pending = screen.getByTestId("email-fact-suggestions-pending");
    expect(pending).toHaveAttribute("role", "status");
    expect(pending).toHaveTextContent("Suggesting facts from this email thread");
    expect(
      screen.queryByTestId("email-fact-suggestions-results")
    ).not.toBeInTheDocument();
    expect(onSuggest).not.toHaveBeenCalled();
  });

  it("shows up to three suggestion cards and toggles native dated source excerpts", () => {
    const suggestions = [
      makeSuggestion(),
      makeSuggestion({
        statement: "Second suggestion.",
        citations: [
          {
            message_id: "msg-2",
            revision: "rev-2",
            sent_at: "2026-03-05T10:00:00Z",
            excerpt: "Second source excerpt.",
          },
        ],
      }),
      makeSuggestion({
        statement: "Third suggestion.",
        citations: [
          {
            message_id: "msg-3",
            revision: "rev-3b",
            sent_at: "2026-03-06T11:00:00Z",
            excerpt: "Third source excerpt.",
          },
        ],
      }),
      makeSuggestion({
        statement: "Fourth suggestion.",
        citations: [
          {
            message_id: "msg-4",
            revision: "rev-4",
            sent_at: "2026-03-07T12:00:00Z",
            excerpt: "Fourth source excerpt.",
          },
        ],
      }),
    ];

    render(
      <EmailFactSuggestions
        ready
        pending={false}
        suggestions={suggestions}
        onSuggest={jest.fn()}
      />
    );

    expect(
      screen.getAllByTestId(/^email-fact-suggestion-\d+$/)
    ).toHaveLength(3);
    expect(screen.getByTestId("email-fact-classification-0")).toHaveTextContent(
      "Suggested rule"
    );
    expect(screen.getByTestId("email-fact-suggestion-0")).toHaveTextContent(
      "Proposed scope: Pricing requests in this thread"
    );
    expect(screen.getByTestId("email-fact-statement-0")).toHaveTextContent(
      "Use the approved rates workbook for pricing."
    );
    expect(screen.getByTestId("email-fact-conflict-0")).toHaveTextContent(
      "The latest reply mentions a different pricing sheet."
    );

    const evidence = screen.getByTestId("email-fact-evidence-0");
    expect(evidence.tagName).toBe("DETAILS");
    expect(evidence).not.toHaveAttribute("open");
    const summary = evidence.querySelector("summary");
    expect(summary).toHaveTextContent("Source excerpts");

    fireEvent.click(summary as HTMLElement);

    expect(evidence).toHaveAttribute("open");
    expect(
      screen.getByText("Always use the approved rates workbook for pricing.")
    ).toBeInTheDocument();
    expect(screen.getByText(/Mar 4, 2026/)).toHaveAttribute(
      "datetime",
      "2026-03-04T09:15:00Z"
    );
  });

  it("announces an error instead of showing results", () => {
    render(
      <EmailFactSuggestions
        ready
        pending={false}
        error="  Model unavailable.  "
        suggestions={[makeSuggestion()]}
        onSuggest={jest.fn()}
      />
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveAttribute(
      "data-testid",
      "email-fact-suggestions-error"
    );
    expect(alert).toHaveTextContent("Model unavailable.");
    expect(
      screen.queryByTestId("email-fact-suggestions-results")
    ).not.toBeInTheDocument();
  });

  it("shows empty feedback when no suggestions are returned", () => {
    const onSuggest = jest.fn();

    render(
      <EmailFactSuggestions
        ready
        pending={false}
        suggestions={[]}
        onSuggest={onSuggest}
      />
    );

    const empty = screen.getByTestId("email-fact-suggestions-empty");
    expect(empty).toHaveAttribute("role", "status");
    expect(empty).toHaveTextContent(
      "No fact suggestions were found in this email thread."
    );
    expect(
      screen.queryByTestId("email-fact-suggestions-results")
    ).not.toBeInTheDocument();
    expect(
      screen.queryByTestId("email-fact-suggestions-pending")
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Suggest facts from this email thread" })
    ).toBeEnabled();
    expect(onSuggest).not.toHaveBeenCalled();
  });
});
