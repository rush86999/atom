import React from "react";
import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { bindAssignmentReplySource, listAssignmentReplySources, recoverAssignmentReplySource } from "@/lib/assignment-api";
import { AssignmentReplySource } from "../AssignmentReplySource";

jest.mock("@/lib/assignment-api", () => ({
  bindAssignmentReplySource: jest.fn(),
  listAssignmentReplySources: jest.fn(),
  recoverAssignmentReplySource: jest.fn(),
}));

const props = { runId: "run-1", questionId: "q-1", taskVersion: 9 };
const response = { correlation_token: "opaque-marker", expires_at: "2099-01-03T12:00:00Z" };

test("an interrupted setup retries with the exact mailbox, answer and deadline", async () => {
  jest.mocked(listAssignmentReplySources).mockResolvedValue([
    { connection_id: "mail", registration_id: "enrollment", name: "Work mailbox" },
  ]);
  const bind = jest.mocked(bindAssignmentReplySource);
  bind.mockRejectedValueOnce(new Error("response lost")).mockResolvedValueOnce(response);
  render(<AssignmentReplySource {...props} />);
  fireEvent.click(screen.getByRole("button", { name: "Wait for a mailbox reply" }));
  fireEvent.change(await screen.findByLabelText("Enrolled mailbox"), { target: { value: "mail" } });
  fireEvent.change(screen.getByLabelText("Expected sender email"), { target: { value: "vendor@example.invalid" } });
  fireEvent.change(screen.getByLabelText("Answer type"), { target: { value: "number" } });
  fireEvent.change(screen.getByLabelText("Reply deadline"), { target: { value: "2099-01-03T12:00" } });
  fireEvent.click(screen.getByRole("button", { name: "Set up reply" }));
  const retry = await screen.findByRole("button", { name: "Retry reply setup" });
  await waitFor(() => expect(retry).toBeEnabled());
  fireEvent.click(retry);
  expect(await screen.findByText("[atom-reply:opaque-marker]")).toBeInTheDocument();
  expect(bind.mock.calls[0]).toEqual(["run-1", "q-1", {
    connection_id: "mail", registration_id: "enrollment",
    expected_sender: "vendor@example.invalid", answer_kind: "number",
    expires_at: new Date("2099-01-03T12:00").toISOString(), expected_task_version: 9,
  }]);
  expect(bind.mock.calls[1]).toEqual(bind.mock.calls[0]);
});

test("reload recovers the marker through the read-only owner endpoint", async () => {
  const recover = jest.mocked(recoverAssignmentReplySource);
  recover.mockResolvedValueOnce({ ...response, answer_kind: "number" });
  render(<AssignmentReplySource {...props} replySourceBound />);
  fireEvent.click(screen.getByRole("button", { name: "Recover reply marker" }));
  expect(await screen.findByText("[atom-reply:opaque-marker]")).toBeInTheDocument();
  expect(recover).toHaveBeenCalledWith("run-1", "q-1");
});

test("a bound lead-time reply shows the required day convention", async () => {
  jest.mocked(recoverAssignmentReplySource).mockResolvedValueOnce({ ...response, answer_kind: "text" });
  render(<AssignmentReplySource {...props} replySourceBound expectedAnswerKind="text"
    answerExample="Answer: 7 business days" />);
  fireEvent.click(screen.getByRole("button", { name: "Recover reply marker" }));
  expect(await screen.findByText("Answer: 7 business days")).toBeInTheDocument();
  expect(screen.getByText(/State business or calendar days explicitly/)).toBeInTheDocument();
});
