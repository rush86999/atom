import { downloadAssignmentDeliverable } from "../assignment-api";
import { apiClient } from "../api-client";

jest.mock("../api-client", () => ({ apiClient: { get: jest.fn() } }));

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
