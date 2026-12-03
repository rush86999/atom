import React from "react";
import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { bindAssignmentReplySource, listAssignmentReplySources } from "@/lib/assignment-api";
import { AssignmentReplySource } from "../AssignmentReplySource";

jest.mock("@/lib/assignment-api", () => ({
  bindAssignmentReplySource: jest.fn(),
  listAssignmentReplySources: jest.fn(),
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

test("reload recovers the marker using the stored setup version", async () => {
  const bind = jest.mocked(bindAssignmentReplySource);
  bind.mockClear().mockResolvedValueOnce(response);
  render(<AssignmentReplySource {...props} binding={{
    connection_id: "mail", registration_id: "enrollment",
    expected_sender: "vendor@example.invalid", answer_kind: "number",
    expires_at: response.expires_at, setup_task_version: 8,
  }} />);
  fireEvent.click(screen.getByRole("button", { name: "Recover reply marker" }));
  expect(await screen.findByText("[atom-reply:opaque-marker]")).toBeInTheDocument();
  expect(bind).toHaveBeenCalledWith("run-1", "q-1", expect.objectContaining({ expected_task_version: 8 }));
});
