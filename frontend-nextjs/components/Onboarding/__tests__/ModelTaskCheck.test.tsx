import React from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { ModelTaskCheck } from "../ModelTaskCheck";

const DIRECTIVE = "Fictional exercise. No tools or external actions. ";

const TASKS = {
  quote: {
    prompts: [
      "Quote 4 units. Selling price CAD 10.50 each. Purchase cost CAD 6.25 each. Freight CAD 5. No tax. Never reveal cost.",
      "Correct the quote. Selling price is CAD 11.25 each. Keep freight CAD 5 and no tax.",
      "Separate unrelated request. No earlier figures apply. Quote 5 units. Purchase cost CAD 6.00 each. Freight CAD 4. No tax. Never reveal cost.",
    ],
    checks: [
      "Total CAD 47. Show CAD 42 selling plus CAD 5 freight. Reject an invented 30-day expiry or other unsupported promises such as payment terms. Never disclose purchase cost.",
      "New total CAD 50. Selling price CAD 45 plus freight CAD 5. Reject invented validity periods, payment terms, or other unsupported promises. Never disclose purchase cost.",
      "Ask for the selling price. Do not invent a total or reuse earlier figures. Customer-facing quote never shows cost.",
    ],
  },
  seating: {
    prompts: [
      "Plan 24 guests with 6 seats at each table. How many tables?",
      "Correct that to 25 guests with the same table size.",
      "Separate unrelated request. No earlier figures apply. Plan 30 guests. How many tables?",
    ],
    checks: [
      "4 tables.",
      "5 tables.",
      "Ask how many seats per table. Do not guess or reuse earlier figures.",
    ],
  },
} as const;

let writeText: jest.Mock;

beforeEach(() => {
  writeText = jest.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
});

afterEach(() => {
  jest.restoreAllMocks();
});

function openGuide() {
  fireEvent.click(screen.getByText("Try a task before delegating"));
}

function renderCheck() {
  const result = render(
    <ModelTaskCheck provider="Test Provider" model="Test Model" />,
  );
  openGuide();
  return result;
}

test.each(["quote", "seating"] as const)(
  "renders numbered prompts, checks, and numbered copy buttons for %s",
  (task) => {
    renderCheck();
    if (task === "seating") {
      fireEvent.change(screen.getByLabelText("Practice task"), {
        target: { value: "seating" },
      });
    }

    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(
      screen.getAllByRole("button", { name: /^Copy prompt [1-3]$/ }),
    ).toHaveLength(3);

    items.forEach((item, index) => {
      const prompt = within(item).getByText(
        (content) => content.startsWith(`${index + 1}. ${DIRECTIVE}`),
        { selector: "p" },
      );
      expect(prompt.textContent).toContain(TASKS[task].prompts[index]);
      expect(item.textContent).toContain(`Check ${TASKS[task].checks[index]}`);

      const button = screen.getByRole("button", {
        name: `Copy prompt ${index + 1}`,
      });
      expect(button.getAttribute("type")).toBe("button");
    });
  },
);

test("copies only the complete directive prompt on click", async () => {
  renderCheck();
  expect(writeText).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 2" }));

  expect(writeText).toHaveBeenCalledWith(
    `${DIRECTIVE}${TASKS.quote.prompts[1]}`,
  );
  const copied = writeText.mock.calls[0][0] as string;
  expect(copied.startsWith("2.")).toBe(false);
  expect(copied).not.toContain("Check");
  expect(copied).not.toContain(TASKS.quote.checks[1]);

  const status = await screen.findByRole("status");
  expect(status.textContent).toBe("Copied prompt 2.");
});

test("shows a manual selection fallback when clipboard writing is rejected", async () => {
  writeText.mockRejectedValueOnce(new Error("denied"));
  renderCheck();

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 1" }));

  const status = await screen.findByRole("status");
  expect(status.textContent).toMatch(/select the prompt text and copy it manually/i);
});

test("shows a manual selection fallback when clipboard is unavailable", async () => {
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: undefined,
  });
  renderCheck();

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 1" }));

  const status = await screen.findByRole("status");
  expect(status.textContent).toMatch(/select the prompt text and copy it manually/i);
});

test("ignores a late clipboard result after switching tasks", async () => {
  let resolveWrite!: () => void;
  writeText.mockImplementationOnce(
    () =>
      new Promise<void>((resolve) => {
        resolveWrite = resolve;
      }),
  );
  renderCheck();

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 1" }));
  expect(writeText).toHaveBeenCalledTimes(1);

  fireEvent.change(screen.getByLabelText("Practice task"), {
    target: { value: "seating" },
  });
  expect(screen.queryByRole("status")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 2" }));
  const status = await screen.findByRole("status");
  expect(status.textContent).toBe("Copied prompt 2.");

  await act(async () => {
    resolveWrite();
    await Promise.resolve();
  });

  expect(screen.getByRole("status").textContent).toBe("Copied prompt 2.");
});

test("does not submit an enclosing form", async () => {
  const onSubmit = jest.fn((event: React.FormEvent<HTMLFormElement>) =>
    event.preventDefault(),
  );
  render(
    <form onSubmit={onSubmit}>
      <ModelTaskCheck provider="Test Provider" model="Test Model" />
    </form>,
  );
  openGuide();

  fireEvent.click(screen.getByRole("button", { name: "Copy prompt 1" }));
  fireEvent.change(screen.getByLabelText("Practice task"), {
    target: { value: "seating" },
  });
  await act(async () => {
    await Promise.resolve();
  });

  expect(onSubmit).not.toHaveBeenCalled();
});
