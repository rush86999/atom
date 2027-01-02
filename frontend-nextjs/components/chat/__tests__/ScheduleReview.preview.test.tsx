import React from "react";
import { render, screen, within } from "@testing-library/react";
import apiClient from "@/lib/api-client";
import { ScheduleReview } from "../ScheduleReview";

jest.mock("@/lib/api-client", () => {
  const api = { get: jest.fn(), post: jest.fn(), put: jest.fn(), delete: jest.fn() };
  return { __esModule: true, default: api, apiClient: api };
});

const request = "Review this schedule without running anything. Every Monday at 9 AM America/Toronto, schedule Fictional Cedar Weekly Review. Show a review-only preview. Do not create or activate a schedule, modify a workflow, or contact anyone.";

test("renders the hosted schedule request as a complete read-only preview", () => {
  render(<ScheduleReview request={request} messageId="00000000-0000-4000-8000-000000000001" />);
  const card = screen.getByText(/Nothing was run, scheduled, or changed\./).closest("section");
  expect(card?.textContent).toMatch(/Fictional Cedar Weekly Review/);
  expect(card?.textContent).toMatch(/Monday/i);
  expect(card?.textContent).toMatch(/9(?::00)?\s*AM/i);
  expect(card?.textContent).toMatch(/(?:America\/)?Toronto/i);
  expect(within(card!).queryByRole("button")).toBeNull();
  expect(apiClient.get).not.toHaveBeenCalled();
  expect(apiClient.post).not.toHaveBeenCalled();
  expect(apiClient.put).not.toHaveBeenCalled();
  expect(apiClient.delete).not.toHaveBeenCalled();
});

test("keeps a period inside the workflow name instead of truncating it", () => {
  const periodRequest =
    "Review this schedule without running anything. Every Monday at 9 AM America/Toronto, schedule St. John's Digest.";
  const result = render(<ScheduleReview request={periodRequest} messageId="00000000-0000-4000-8000-000000000002" />);
  expect(result.container.textContent).not.toMatch(/\bSt\b(?!\.)/);
  if (result.queryByTestId("schedule-review-preview")) {
    expect(result.container.textContent).toMatch(/St\. John's Digest/);
  }
  expect(result.queryByRole("button")).toBeNull();
  expect(apiClient.get).not.toHaveBeenCalled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test("fails closed when a later sentence corrects the schedule", () => {
  const correctionRequest =
    "Review this schedule without running anything. Every Monday at 9 AM America/Toronto, schedule Weekly Report. Actually do it at 10 AM instead. Do not run anything.";
  const result = render(<ScheduleReview request={correctionRequest} />);
  expect(result.queryByTestId("schedule-review-preview")).toBeNull();
  expect(result.queryByRole("button")).toBeNull();
  expect(apiClient.get).not.toHaveBeenCalled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

test.each([
  "Review this schedule without running anything. Not every Monday at 9 AM America/Toronto, schedule Fictional Cedar Weekly Review. Do not activate it.",
  "Review this schedule without running anything. Every Monday and Wednesday at 9 AM America/Toronto, schedule Fictional Cedar Weekly Review. Do not activate it.",
  "Review this schedule without running anything. Every Monday at 9 AM, schedule Fictional Cedar Weekly Review. Show a review-only preview.",
  "Review this schedule without running anything. Every Monday at 9 AM America/Toronto, prepare a report. Show a review-only preview.",
])("does not offer action controls for an incomplete or ambiguous review", (text) => {
  const result = render(<ScheduleReview request={text} />);
  expect(result.queryByRole("button")).toBeNull();
  expect(result.queryByTestId("schedule-review-preview")).toBeNull();
  expect(apiClient.get).not.toHaveBeenCalled();
  expect(apiClient.post).not.toHaveBeenCalled();
});
