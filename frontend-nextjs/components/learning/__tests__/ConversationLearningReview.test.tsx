import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";

jest.mock("@/lib/conversation-learning-api", () => ({
  __esModule: true,
  listLearningCandidates: jest.fn(),
  listLearningEmployees: jest.fn(),
  getLearningCandidate: jest.fn(),
  getLearningCandidateHistory: jest.fn(),
  createLearningCandidate: jest.fn(),
  reviseLearningCandidate: jest.fn(),
  resolveLearningDependency: jest.fn(),
  confirmLearningCandidate: jest.fn(),
  promoteLearningCandidate: jest.fn(),
  applyLearningCandidate: jest.fn(),
  rejectLearningCandidate: jest.fn(),
  getConversationEvidence: jest.fn(),
  previewEmailFactSuggestions: jest.fn(),
}));

import {
  confirmLearningCandidate,
  createLearningCandidate,
  getConversationEvidence,
  getLearningCandidate,
  listLearningCandidates,
  listLearningEmployees,
  previewEmailFactSuggestions,
  promoteLearningCandidate,
  rejectLearningCandidate,
  resolveLearningDependency,
  reviseLearningCandidate,
} from "@/lib/conversation-learning-api";
import { ConversationLearningReview } from "../ConversationLearningReview";

function payload(overrides: Record<string, any> = {}) {
  const review = {
    candidate_id: "lc-1",
    status: "needs_clarification",
    revision: 1,
    digest: "digest-1",
    review_ready: false,
    proposed_lesson: "Use the approved rates workbook for pricing.",
    where_it_applies: { applies_to: ["pricing"], context: {} },
    referenced_data_and_versions: [{
      reference: "the attached workbook",
      relation: "attachment",
      status: "ambiguous",
      basis: "multiple_attachments",
      resource_id: null,
      file_name: null,
      sheet: null,
      source_version: null,
      candidates: [{
        resource_id: "ds-1",
        dataset_name: "rates",
        original_file_name: "rates.xlsx",
        sheet: "Rates",
        source_version: "v1",
        status: "active",
      }],
    }],
    method_and_assumptions: {
      method_status: "explicit",
      method: {
        intended_outcome: "Price the order",
        operation: "multiply_sum",
        inputs: [
          { concept: "quantity", column: "Qty", unit: "units" },
          { concept: "unit_price", column: "Price", unit: "USD" },
        ],
        transformation: "quantity * unit_price",
        assumptions: ["Prices exclude tax"],
        exceptions: [],
      },
    },
    exceptions: [{ field: "Region", equals: "north" }],
    unresolved_questions: [{
      dependency_id: "dep-1",
      kind: "attachment",
      status: "ambiguous",
      question: "Which resource did 'the attached workbook' mean?",
      resource_id: null,
    }],
    supporting_messages: [{
      message_id: "m1",
      is_authority: true,
    }],
    authority: {
      message_id: "m1",
      excerpt: "Use the attached workbook",
    },
    confirmed_by: null,
    confirmed_revision: null,
    rejected_by: null,
    rejected_reason: "",
    invalidated_reason: "",
    promoted_entry_id: null,
    ...overrides,
  };
  return {
    candidate: { candidate_id: "lc-1", revision: review.revision },
    review,
    review_ready: review.review_ready,
    blocking: [],
  };
}

describe("ConversationLearningReview", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    (listLearningEmployees as jest.Mock).mockResolvedValue([{
      id: "agent-1",
      name: "Agent One",
      status: "supervised",
      category: "sales",
      role: "sales_assistant",
    }]);
  });

  it("shows the evidence chain and resolves a dependency before confirmation", async () => {
    (listLearningCandidates as jest.Mock).mockResolvedValue([payload()]);
    (resolveLearningDependency as jest.Mock).mockResolvedValue(payload({
      status: "review_ready",
      review_ready: true,
      unresolved_questions: [],
    }));
    (confirmLearningCandidate as jest.Mock).mockResolvedValue(payload({
      status: "confirmed",
      review_ready: true,
      unresolved_questions: [],
      confirmed_by: "owner",
      confirmed_revision: 1,
    }));
    (promoteLearningCandidate as jest.Mock).mockResolvedValue({
      lesson_id: "lesson-1",
      candidate: { candidate_id: "lc-1", status: "promoted" },
    });

    render(<ConversationLearningReview threadId="thread-1" reviewer="owner" />);

    expect(await screen.findByTestId("learning-proposed-lesson")).toHaveTextContent(
      "Use the approved rates workbook for pricing."
    );
    expect(screen.getByTestId("learning-applies-to")).toHaveTextContent("pricing");
    expect(screen.getByTestId("learning-references")).toHaveTextContent("rates.xlsx");
    expect(screen.getByTestId("learning-method")).toHaveTextContent("multiply_sum");
    expect(screen.getByTestId("learning-exceptions")).toHaveTextContent("north");
    expect(screen.getByTestId("learning-unresolved")).toHaveTextContent(
      "Which resource did 'the attached workbook' mean?"
    );
    expect(screen.getByTestId("learning-confirm")).toBeDisabled();

    fireEvent.change(screen.getByTestId("learning-resource-dep-1"), {
      target: { value: "ds-1" },
    });
    fireEvent.click(screen.getByTestId("learning-resolve-dep-1"));

    await waitFor(() => {
      expect(resolveLearningDependency).toHaveBeenCalledWith(
        "thread-1", "lc-1",
        expect.objectContaining({
          dependency_id: "dep-1",
          resource_id: "ds-1",
          confirmed_by: "owner",
        }),
        "email",
      );
    });
    expect(await screen.findByText("No unresolved questions.")).toBeInTheDocument();
    expect(screen.getByTestId("learning-confirm")).toBeEnabled();

    fireEvent.click(screen.getByTestId("learning-confirm"));
    await waitFor(() => {
      expect(confirmLearningCandidate).toHaveBeenCalledWith(
        "thread-1", "lc-1", "owner", 1, "email", "review_ready");
    });
    expect(screen.getByTestId("learning-promote")).toBeEnabled();

    fireEvent.click(screen.getByTestId("learning-promote"));
    await waitFor(() => {
      expect(promoteLearningCandidate).toHaveBeenCalledWith(
        "thread-1", "lc-1", "owner", 1, "digest-1", "email", "confirmed");
    });
  });

  it("rejects a proposal without promoting it", async () => {
    (listLearningCandidates as jest.Mock).mockResolvedValue([payload()]);
    (rejectLearningCandidate as jest.Mock).mockResolvedValue(payload({
      status: "rejected",
      rejected_by: "owner",
      rejected_reason: "Rejected in review",
    }));

    render(<ConversationLearningReview threadId="thread-1" reviewer="owner" />);
    fireEvent.click(await screen.findByTestId("learning-reject"));

    await waitFor(() => {
      expect(rejectLearningCandidate).toHaveBeenCalledWith(
        "thread-1", "lc-1", "owner", "Rejected in review", "email", 1,
        "needs_clarification");
    });
    expect(await screen.findByTestId("learning-notice")).toHaveTextContent(
      "No lesson was written."
    );
  });

  it("drafts a candidate with an explicit method", async () => {
    (listLearningCandidates as jest.Mock).mockResolvedValue([]);
    (createLearningCandidate as jest.Mock).mockResolvedValue(payload());

    render(<ConversationLearningReview threadId="thread-1" reviewer="owner" />);
    fireEvent.change(await screen.findByTestId("learning-employee-select"), {
      target: { value: "agent-1" },
    });
    fireEvent.change(screen.getByTestId("learning-lesson-input"), {
      target: { value: "Use net price." },
    });
    fireEvent.change(screen.getByTestId("learning-column-1"), {
      target: { value: "Price" },
    });
    fireEvent.click(screen.getByTestId("learning-draft-button"));

    await waitFor(() => {
      expect(createLearningCandidate).toHaveBeenCalledWith(
        expect.objectContaining({
          thread_id: "thread-1",
          agent_id: "agent-1",
          proposed_lesson: "Use net price.",
          method_status: "explicit",
          method: expect.objectContaining({
            operation: "sum",
            inputs: expect.arrayContaining([
              expect.objectContaining({ column: "Price", unit: "USD" }),
            ]),
          }),
        })
      );
    });
  });

  it("drafts a guidance-only lesson without a dummy calculation", async () => {
    (listLearningCandidates as jest.Mock).mockResolvedValue([]);
    (createLearningCandidate as jest.Mock).mockResolvedValue(payload());

    render(<ConversationLearningReview threadId="thread-1" reviewer="owner" />);
    fireEvent.change(await screen.findByTestId("learning-employee-select"), {
      target: { value: "agent-1" },
    });
    fireEvent.change(screen.getByTestId("learning-lesson-input"), {
      target: { value: "Open quote emails with 'Dear colleague,'." },
    });
    fireEvent.change(screen.getByTestId("learning-applies-input"), {
      target: { value: "email" },
    });
    fireEvent.click(screen.getByTestId("learning-guidance-only"));
    fireEvent.change(screen.getByTestId("learning-format-input"), {
      target: { value: '{"greeting":"Dear colleague,"}' },
    });
    fireEvent.click(screen.getByTestId("learning-draft-button"));

    await waitFor(() => {
      expect(createLearningCandidate).toHaveBeenCalledWith(
        expect.objectContaining({
          method: {},
          method_status: "not_applicable",
          format_spec: { greeting: "Dear colleague," },
        })
      );
    });
  });

  it("adopts an email fact suggestion as a draft and binds its citations only on explicit draft", async () => {
    const sourceRevision = "email-source-revision-7f3a9c";
    const statement = "Open quote emails with 'Dear colleague,'.";
    const citation = {
      message_id: "msg-42",
      revision: "2",
      sent_at: "2026-02-03T10:15:00Z",
      excerpt: "Please always open quote emails with 'Dear colleague,'.",
    };
    (listLearningCandidates as jest.Mock).mockResolvedValue([]);
    (createLearningCandidate as jest.Mock).mockResolvedValue(payload());
    (getConversationEvidence as jest.Mock).mockResolvedValue({
      source_revision: sourceRevision,
      messages: [{
        message_id: "msg-42",
        role: "user",
        authored_segments: [citation.excerpt],
      }],
    });
    (previewEmailFactSuggestions as jest.Mock).mockResolvedValue({
      available: true,
      source_revision: sourceRevision,
      suggestions: [{
        classification: "standing_rule",
        statement,
        scope: "email",
        citations: [citation],
      }],
    });

    render(<ConversationLearningReview threadId="thread-1" reviewer="owner" />);
    fireEvent.change(await screen.findByTestId("learning-employee-select"), {
      target: { value: "agent-1" },
    });
    fireEvent.click(screen.getByTestId("email-fact-suggestions-button"));

    await waitFor(() => {
      expect(getConversationEvidence).toHaveBeenCalledWith("thread-1", "email");
      expect(previewEmailFactSuggestions).toHaveBeenCalledWith({
        agent_id: "agent-1",
        thread_id: "thread-1",
        source_revision: sourceRevision,
      });
    });
    fireEvent.click(await screen.findByTestId("email-fact-use-draft-0"));

    expect(screen.getByTestId("learning-lesson-input")).toHaveValue(statement);
    expect(screen.getByTestId("learning-guidance-only")).toBeChecked();
    const binding = screen.getByTestId("learning-email-draft-binding");
    expect(binding).toHaveTextContent(
      "1 source citation(s) kept from the email preview."
    );
    expect(binding).not.toHaveTextContent(sourceRevision);
    expect(binding).not.toHaveTextContent(/source revision/i);
    expect(binding).not.toHaveTextContent(/detached/i);
    expect(createLearningCandidate).not.toHaveBeenCalled();
    expect(confirmLearningCandidate).not.toHaveBeenCalled();
    expect(promoteLearningCandidate).not.toHaveBeenCalled();

    const draftButton = screen.getByTestId("learning-draft-button");
    expect(draftButton).toBeDisabled();
    fireEvent.click(draftButton);
    expect(createLearningCandidate).not.toHaveBeenCalled();

    fireEvent.change(screen.getByTestId("learning-customer-input"), {
      target: { value: "Acme" },
    });
    expect(draftButton).toBeEnabled();
    fireEvent.click(draftButton);

    await waitFor(() => {
      expect(createLearningCandidate).toHaveBeenCalledTimes(1);
    });
    expect(createLearningCandidate).toHaveBeenCalledWith(
      expect.objectContaining({
        thread_id: "thread-1",
        source_kind: "email",
        agent_id: "agent-1",
        proposed_lesson: statement,
        method: {},
        method_status: "not_applicable",
        context: { customer: "Acme" },
        email_source_binding: {
          source_revision: sourceRevision,
          citations: [{
            message_id: citation.message_id,
            revision: citation.revision,
            excerpt: citation.excerpt,
          }],
        },
      }),
    );
    expect(confirmLearningCandidate).not.toHaveBeenCalled();
    expect(promoteLearningCandidate).not.toHaveBeenCalled();
  });

  it("shows persisted email source citations when reopening an existing mentor lesson before confirmation", async () => {
    const sourceRevision = "email-source-revision-7f3a9c";
    const exactExcerpt = "  Please open with 'Dear colleague,'\n    and keep the greeting.  ";
    const evidenceExcerpt = "Use the approved rate card.";
    const undatedExcerpt = "Keep the closing short.";
    (getLearningCandidate as jest.Mock).mockResolvedValue(payload({
      status: "review_ready",
      review_ready: true,
      unresolved_questions: [],
      email_source_binding: {
        source_revision: sourceRevision,
        citations: [
          {
            message_id: "msg-42",
            revision: "2",
            sent_at: "2026-02-03T10:15:00Z",
            excerpt: exactExcerpt,
          },
          {
            message_id: "msg-43",
            revision: "1",
            excerpt: evidenceExcerpt,
          },
          {
            message_id: "msg-99",
            revision: "1",
            excerpt: undatedExcerpt,
          },
        ],
      },
    }));
    (getConversationEvidence as jest.Mock).mockResolvedValue({
      source_revision: sourceRevision,
      messages: [
        {
          message_id: "msg-42",
          revision: "2",
          role: "user",
          sent_at: "2026-02-03T10:15:00Z",
          authored_segments: [exactExcerpt],
        },
        {
          message_id: "msg-43",
          revision: "1",
          role: "user",
          sent_at: "2026-02-04T09:30:00Z",
          authored_segments: [evidenceExcerpt],
        },
        {
          message_id: "msg-99",
          revision: "2",
          role: "user",
          sent_at: "2026-02-05T08:00:00Z",
          authored_segments: [undatedExcerpt],
        },
      ],
    });

    render(
      <ConversationLearningReview
        threadId="thread-1"
        candidateId="lc-1"
        reviewer="owner"
      />,
    );

    expect(await screen.findByTestId("learning-proposed-lesson")).toHaveTextContent(
      "Use the approved rates workbook for pricing."
    );
    expect(getLearningCandidate).toHaveBeenCalledWith("thread-1", "lc-1", "email");
    expect(confirmLearningCandidate).not.toHaveBeenCalled();

    const binding = screen.getByTestId("learning-email-source-binding");
    expect(binding).toHaveTextContent("Source excerpts");
    expect(binding).not.toHaveTextContent(sourceRevision);
    expect(binding).not.toHaveTextContent(/source revision/i);

    const evidence = screen.getByTestId("learning-email-source-binding-evidence");
    expect(evidence.tagName).toBe("DETAILS");
    expect(evidence).not.toHaveAttribute("open");

    const excerpts = Array.from(binding.querySelectorAll("blockquote"));
    expect(excerpts.map((node) => node.textContent)).toEqual([
      exactExcerpt,
      evidenceExcerpt,
      undatedExcerpt,
    ]);
    expect(excerpts[0]).toHaveClass("whitespace-pre-wrap");
    expect(getConversationEvidence).toHaveBeenCalledTimes(0);
    expect(binding.querySelectorAll("time")).toHaveLength(1);

    const summary = evidence.querySelector("summary");
    expect(summary).not.toBeNull();
    fireEvent.click(summary!);
    // jsdom may open on click without dispatching the native toggle event (or
    // defer it). Open the disclosure and dispatch its actual toggle event.
    if (!evidence.open) evidence.open = true;
    fireEvent(evidence, new Event("toggle"));

    await waitFor(() => {
      expect(evidence).toHaveAttribute("open");
      expect(getConversationEvidence).toHaveBeenCalledWith("thread-1", "email");
      expect(binding.querySelectorAll("time")).toHaveLength(2);
    });
    expect(getConversationEvidence).toHaveBeenCalledTimes(1);
    const times = Array.from(binding.querySelectorAll("time"));
    expect(times[0]).toHaveAttribute("dateTime", "2026-02-03T10:15:00Z");
    expect(times[0]).toHaveTextContent(/Feb 3, 2026/);
    expect(times[1]).toHaveAttribute("dateTime", "2026-02-04T09:30:00Z");
    expect(times[1]).toHaveTextContent(/Feb 4, 2026/);
    expect(excerpts[2].closest("figure")?.querySelector("time")).toBeNull();
    expect(screen.getByTestId("learning-confirm")).toBeEnabled();
  });

  it("resets an open saved source disclosure on candidate switch without auto-fetching", async () => {
    const sourceRevisionA = "email-source-revision-candidate-a";
    const sourceRevisionB = "email-source-revision-candidate-b";
    const excerptA = "  Candidate A keeps this exact quote\n    with spacing.  ";
    const excerptB = "  Candidate B keeps this new quote\n    with exact spacing.  ";
    const candidateA = payload({
      status: "review_ready",
      review_ready: true,
      unresolved_questions: [],
      email_source_binding: {
        source_revision: sourceRevisionA,
        citations: [{
          message_id: "msg-a",
          revision: "1",
          excerpt: excerptA,
        }],
      },
    });
    const candidateB = payload({
      candidate_id: "lc-2",
      status: "review_ready",
      review_ready: true,
      revision: 3,
      proposed_lesson: "Use the second saved lesson.",
      unresolved_questions: [],
      email_source_binding: {
        source_revision: sourceRevisionB,
        citations: [{
          message_id: "msg-b",
          revision: "4",
          excerpt: excerptB,
        }],
      },
    });
    candidateB.candidate = { candidate_id: "lc-2", revision: 3 };
    (listLearningCandidates as jest.Mock).mockResolvedValue([
      candidateA,
      candidateB,
    ]);
    (getConversationEvidence as jest.Mock).mockResolvedValue({
      source_revision: sourceRevisionA,
      messages: [
        {
          message_id: "msg-a",
          revision: "1",
          role: "user",
          sent_at: "2026-03-01T10:00:00Z",
          authored_segments: [excerptA],
        },
        {
          message_id: "msg-b",
          revision: "4",
          role: "user",
          sent_at: "2026-04-02T11:30:00Z",
          authored_segments: [excerptB],
        },
      ],
    });

    render(<ConversationLearningReview threadId="thread-1" reviewer="owner" />);

    expect(await screen.findByTestId("learning-proposed-lesson")).toHaveTextContent(
      "Use the approved rates workbook for pricing."
    );
    const candidateSelect = screen.getByTestId("learning-candidate-select");
    const firstBinding = screen.getByTestId("learning-email-source-binding");
    const firstEvidence = screen.getByTestId(
      "learning-email-source-binding-evidence"
    );
    expect(firstEvidence).not.toHaveAttribute("open");
    expect(Array.from(firstBinding.querySelectorAll("blockquote")).map(
      (node) => node.textContent
    )).toEqual([excerptA]);
    expect(getConversationEvidence).toHaveBeenCalledTimes(0);

    fireEvent.click(firstEvidence.querySelector("summary")!);
    if (!firstEvidence.open) firstEvidence.open = true;
    fireEvent(firstEvidence, new Event("toggle"));
    await waitFor(() => {
      expect(firstEvidence).toHaveAttribute("open");
      expect(getConversationEvidence).toHaveBeenCalledTimes(1);
      expect(firstBinding.querySelectorAll("time")).toHaveLength(1);
    });
    expect(firstBinding.querySelector("time")).toHaveAttribute(
      "dateTime",
      "2026-03-01T10:00:00Z"
    );

    fireEvent.change(candidateSelect, { target: { value: "lc-2" } });
    expect(await screen.findByTestId("learning-proposed-lesson")).toHaveTextContent(
      "Use the second saved lesson."
    );
    const secondBinding = screen.getByTestId("learning-email-source-binding");
    const secondEvidence = screen.getByTestId(
      "learning-email-source-binding-evidence"
    );
    expect(secondEvidence).not.toBe(firstEvidence);
    expect(secondEvidence).not.toHaveAttribute("open");
    expect(getConversationEvidence).toHaveBeenCalledTimes(1);
    expect(Array.from(secondBinding.querySelectorAll("blockquote")).map(
      (node) => node.textContent
    )).toEqual([excerptB]);
    expect(secondBinding.querySelectorAll("time")).toHaveLength(0);

    fireEvent.click(secondEvidence.querySelector("summary")!);
    if (!secondEvidence.open) secondEvidence.open = true;
    fireEvent(secondEvidence, new Event("toggle"));
    await waitFor(() => {
      expect(secondEvidence).toHaveAttribute("open");
      expect(getConversationEvidence).toHaveBeenCalledTimes(2);
      expect(secondBinding.querySelectorAll("time")).toHaveLength(1);
    });
    expect(secondBinding.querySelector("time")).toHaveAttribute(
      "dateTime",
      "2026-04-02T11:30:00Z"
    );
    expect(Array.from(secondBinding.querySelectorAll("blockquote")).map(
      (node) => node.textContent
    )).toEqual([excerptB]);
  });

  it("drafts a mentor-entered service unit price only for an email-bound lesson with a typed qualification", async () => {
    const sourceRevision = "email-source-revision-price-1";
    const statement = "Charge the approved service rate for onboarding.";
    const citation = {
      message_id: "msg-71",
      revision: "3",
      sent_at: "2026-05-06T09:00:00Z",
      excerpt: "Use the approved service rate for onboarding.",
    };
    (listLearningCandidates as jest.Mock).mockResolvedValue([]);
    (createLearningCandidate as jest.Mock).mockResolvedValue(payload());
    (getConversationEvidence as jest.Mock).mockResolvedValue({
      source_revision: sourceRevision,
      messages: [{
        message_id: "msg-71",
        role: "user",
        authored_segments: [citation.excerpt],
      }],
    });
    (previewEmailFactSuggestions as jest.Mock).mockResolvedValue({
      available: true,
      source_revision: sourceRevision,
      suggestions: [{
        classification: "standing_rule",
        statement,
        scope: "email",
        citations: [citation],
      }],
    });

    render(<ConversationLearningReview threadId="thread-1" reviewer="owner" />);
    fireEvent.change(await screen.findByTestId("learning-employee-select"), {
      target: { value: "agent-1" },
    });
    expect(screen.queryByTestId("learning-terms-service-unit-price")).toBeNull();

    fireEvent.click(screen.getByTestId("email-fact-suggestions-button"));
    fireEvent.click(await screen.findByTestId("email-fact-use-draft-0"));

    expect(screen.getByTestId("learning-terms-service-unit-price")).toBeInTheDocument();
    fireEvent.change(screen.getByTestId("learning-terms-service-unit-price"), {
      target: { value: "125.00" },
    });
    fireEvent.change(screen.getByTestId("learning-terms-service-unit-price-currency"), {
      target: { value: "USD" },
    });
    fireEvent.change(screen.getByTestId("learning-terms-service-unit-price-unit"), {
      target: { value: "hour" },
    });
    fireEvent.change(screen.getByTestId("learning-customer-input"), {
      target: { value: "Acme" },
    });

    const draftButton = screen.getByTestId("learning-draft-button");
    expect(draftButton).toBeDisabled();
    expect(screen.getByTestId("learning-terms-service-price-hint")).toHaveTextContent(
      "typed qualification"
    );

    fireEvent.change(screen.getByTestId("learning-terms-service-unit-price-unit"), {
      target: { value: "" },
    });
    fireEvent.change(screen.getByTestId("learning-qualification-input"), {
      target: { value: "enterprise" },
    });
    expect(draftButton).toBeDisabled();
    expect(screen.getByTestId("learning-terms-service-price-hint")).toHaveTextContent(
      "amount, a currency and a unit"
    );

    fireEvent.change(screen.getByTestId("learning-terms-service-unit-price-unit"), {
      target: { value: "hour" },
    });
    expect(draftButton).toBeEnabled();
    fireEvent.click(draftButton);

    await waitFor(() => {
      expect(createLearningCandidate).toHaveBeenCalledTimes(1);
    });
    expect(createLearningCandidate).toHaveBeenCalledWith(
      expect.objectContaining({
        thread_id: "thread-1",
        source_kind: "email",
        agent_id: "agent-1",
        proposed_lesson: statement,
        context: { customer: "Acme", qualification: "enterprise" },
        commercial_terms: {
          service_unit_price: { value: "125.00", currency: "USD", unit: "hour" },
        },
        email_source_binding: {
          source_revision: sourceRevision,
          citations: [{
            message_id: citation.message_id,
            revision: citation.revision,
            excerpt: citation.excerpt,
          }],
        },
      }),
    );
    expect(confirmLearningCandidate).not.toHaveBeenCalled();
    expect(promoteLearningCandidate).not.toHaveBeenCalled();
  });

  it("shows the saved service unit price with amount, currency and unit and revises it under typed qualification", async () => {
    const sourceRevision = "email-source-revision-price-2";
    const citation = {
      message_id: "msg-88",
      revision: "1",
      sent_at: "2026-06-01T12:00:00Z",
      excerpt: "Our onboarding service rate is approved for enterprise accounts.",
    };
    const savedTerms = {
      currency: { value: "USD" },
      freight: { value: "150.00", currency: "USD" },
      service_unit_price: { value: "125.00", currency: "USD", unit: "hour" },
    };
    const saved = payload({
      status: "review_ready",
      review_ready: true,
      unresolved_questions: [],
      where_it_applies: {
        applies_to: ["pricing"],
        context: {
          customer: "Acme", qualification: "enterprise",
          effective_from: "2026-06-01T14:00:00Z",
          effective_to: "2026-06-01T17:00:00Z",
        },
      },
      commercial_terms: savedTerms,
      email_source_binding: {
        source_revision: sourceRevision,
        citations: [citation],
      },
    });
    (listLearningCandidates as jest.Mock).mockResolvedValue([saved]);
    (reviseLearningCandidate as jest.Mock).mockResolvedValue(payload({
      status: "review_ready",
      review_ready: true,
      revision: 2,
      unresolved_questions: [],
      where_it_applies: {
        applies_to: ["pricing"],
        context: { customer: "Acme", qualification: "enterprise" },
      },
      commercial_terms: {
        ...savedTerms,
        service_unit_price: { value: "150.00", currency: "USD", unit: "hour" },
      },
      email_source_binding: {
        source_revision: sourceRevision,
        citations: [citation],
      },
    }));

    render(<ConversationLearningReview threadId="thread-1" reviewer="owner" />);

    expect(await screen.findByTestId("learning-term-service-unit-price")).toHaveTextContent(
      "125.00 USD per hour · effective 2026-06-01 to 2026-06-01 (UTC)"
    );
    expect(screen.getByTestId("learning-email-source-binding")).toHaveTextContent(
      citation.excerpt
    );
    expect(screen.getByTestId("learning-term-currency")).toHaveTextContent("USD");
    expect(screen.getByTestId("learning-term-freight")).toHaveTextContent("150.00 USD");
    expect(confirmLearningCandidate).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("learning-revise"));
    expect(screen.getByTestId("learning-edit-terms-service-unit-price")).toHaveValue("125.00");
    expect(screen.getByTestId("learning-edit-terms-service-unit-price-currency")).toHaveValue("USD");
    expect(screen.getByTestId("learning-edit-terms-service-unit-price-unit")).toHaveValue("hour");

    fireEvent.change(screen.getByTestId("learning-edit-qualification-input"), {
      target: { value: "" },
    });
    fireEvent.change(screen.getByTestId("learning-edit-terms-service-unit-price"), {
      target: { value: "150.00" },
    });
    const saveButton = screen.getByTestId("learning-revise-save");
    expect(saveButton).toBeDisabled();
    expect(screen.getByTestId("learning-edit-terms-service-price-hint")).toHaveTextContent(
      "typed qualification"
    );

    fireEvent.change(screen.getByTestId("learning-edit-qualification-input"), {
      target: { value: "enterprise" },
    });
    fireEvent.change(screen.getByTestId("learning-edit-terms-service-unit-price-unit"), {
      target: { value: "" },
    });
    expect(saveButton).toBeDisabled();
    expect(screen.getByTestId("learning-edit-terms-service-price-hint")).toHaveTextContent(
      "amount, a currency and a unit"
    );

    fireEvent.change(screen.getByTestId("learning-edit-terms-service-unit-price-unit"), {
      target: { value: "hour" },
    });
    const from = screen.getByTestId("learning-edit-terms-service-unit-price-effective-from");
    const to = screen.getByTestId("learning-edit-terms-service-unit-price-effective-to");
    expect(from).toHaveValue("2026-06-01");
    expect(to).toHaveValue("2026-06-01");
    expect(saveButton).toBeEnabled();
    fireEvent.change(to, { target: { value: "2026-05-31" } });
    expect(saveButton).toBeDisabled();
    fireEvent.change(to, { target: { value: "" } });
    expect(saveButton).toBeEnabled();
    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(reviseLearningCandidate).toHaveBeenCalledTimes(1);
    });
    expect(reviseLearningCandidate).toHaveBeenCalledWith(
      "thread-1",
      "lc-1",
      expect.objectContaining({
        expected_revision: 1,
        expected_status: "review_ready",
        context: {
          customer: "Acme", qualification: "enterprise",
          effective_from: "2026-06-01T14:00:00Z",
        },
        commercial_terms: {
          currency: { value: "USD" },
          freight: { value: "150.00", currency: "USD" },
          service_unit_price: { value: "150.00", currency: "USD", unit: "hour" },
        },
      }),
      "email",
    );
    expect(confirmLearningCandidate).not.toHaveBeenCalled();
    expect(promoteLearningCandidate).not.toHaveBeenCalled();
  });
});
