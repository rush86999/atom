import { recheckAssignmentRead, recordAssignmentDisposition, downloadAssignmentDeliverable, listAssignmentReplySources, resolveAssignmentGap } from "../assignment-api";
import { apiClient } from "../api-client";

jest.mock("../api-client", () => ({ apiClient: { get: jest.fn(), post: jest.fn() } }));

test.each([
  ['attachment; filename="quote.docx"', "quote.docx"],
  ["attachment; filename*=utf-8''Review%20deck.pptx", "Review deck.pptx"],
  ["attachment; filename*=utf-8''R%C3%A9sum%C3%A9%20%E2%80%93%20review.docx", "Résumé – review.docx"],
  ['attachment; filename="fallback.docx"; filename*=UTF-8\'\'%Q2', "fallback.docx"],
  ["", "assignment-artifact"],
])("reads the saved filename from %s", async (header, expected) => {
  const blob = new Blob(["test file"]);
  (apiClient.get as jest.Mock).mockResolvedValue({
    data: blob,
    headers: { "content-disposition": header },
  });

  await expect(downloadAssignmentDeliverable("run-1", "result-1"))
    .resolves.toEqual({ blob, filename: expected });
});

test("keeps assignment replies on the legacy mail registration, not a calendar domain", async () => {
  (apiClient.get as jest.Mock).mockResolvedValue({
    data: {
      sources: [{
        connection_id: "connection-one",
        name: "Shared inbox",
        registration: {
          phase: "registered", enabled: true, operation_id: "mail-registration",
          event_types: ["message.created"],
        },
        event_domains: [{
          domain: "calendar", label: "Calendar", selected_domain: "calendar",
          events: [{ key: "calendar.event.created", label: "New calendar event" }],
          registration: {
            phase: "registered", enabled: true, operation_id: "calendar-registration",
            event_types: ["calendar.event.created"],
          },
        }],
      }],
    },
  });

  await expect(listAssignmentReplySources()).resolves.toEqual([
    { connection_id: "connection-one", name: "Shared inbox", registration_id: "mail-registration" },
  ]);
});

test("sends a trimmed correction note only when the note is nonblank", async () => {
  (apiClient.post as jest.Mock).mockResolvedValue({ data: { run_id: "a/b" } });
  await recheckAssignmentRead("a/b", "x?y", "op-1", "  bill total corrected  ");
  expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/a%2Fb/retry/x%3Fy",
    {
      expected_operation_id: "op-1",
      reason: "Recheck requested",
      correction_note: "bill total corrected",
    },
    expect.objectContaining({retry: false}),
  );

  (apiClient.post as jest.Mock).mockClear();
  await recheckAssignmentRead("a/b", "x?y", "op-1", "   ");
  expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/a%2Fb/retry/x%3Fy",
    {
      expected_operation_id: "op-1",
      reason: "Recheck requested",
    },
    expect.objectContaining({retry: false}),
  );
});

test("rechecks one operation without automatic transport retries", async () => {
  (apiClient.post as jest.Mock).mockResolvedValue({ data: { run_id: "a/b" } });
  await recheckAssignmentRead("a/b", "x?y", "op-1");
  expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/a%2Fb/retry/x%3Fy",
    expect.objectContaining({expected_operation_id: "op-1"}),
    expect.objectContaining({retry: false}),
  );
});

test("records a trimmed required review disposition without automatic retries", async () => {
  (apiClient.post as jest.Mock).mockClear();
  const response = {
    run_id: "a/b",
    status: "recorded",
    disposition: {
      decision: "accept_failure",
      note: "Bill line 2 remains unmatched; reviewed and accepted.",
      reviewer_id: "reviewer-7",
      operation_id: "op-1",
      at: "2026-12-14T09:30:00Z",
    },
  };
  (apiClient.post as jest.Mock).mockResolvedValue({ data: response });

  await expect(recordAssignmentDisposition(
    "a/b",
    "x?y",
    "op-1",
    "  Bill line 2 remains unmatched; reviewed and accepted.  ",
  )).resolves.toEqual(response);
  expect(apiClient.post).toHaveBeenCalledTimes(1);
  expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/a%2Fb/disposition/x%3Fy",
    {
      expected_operation_id: "op-1",
      disposition: "accept_failure",
      note: "Bill line 2 remains unmatched; reviewed and accepted.",
    },
    expect.objectContaining({ retry: false }),
  );
});

test("rejects blank or overlong review notes before posting", async () => {
  (apiClient.post as jest.Mock).mockClear();

  await expect(recordAssignmentDisposition("run-1", "step-1", "op-1", "   "))
    .rejects.toThrow(/review note/i);
  await expect(recordAssignmentDisposition("run-1", "step-1", "op-1", "x".repeat(301)))
    .rejects.toThrow(/300/);
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("resolves one gap without duplicate requests after a model continuation", async () => {
  (apiClient.post as jest.Mock).mockClear();
  (apiClient.post as jest.Mock).mockResolvedValue({ data: { run_id: "a/b" } });
  await resolveAssignmentGap("a/b", "q?1", "Answered", "evidence-1");
  expect(apiClient.post).toHaveBeenCalledTimes(1);
  expect(apiClient.post).toHaveBeenCalledWith(
    "/api/assignments/a%2Fb/gaps/q%3F1/resolve",
    { resolution: "Answered", evidence: "evidence-1" },
    { timeout: 300000, retry: false },
  );
});
