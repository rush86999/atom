import React from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { ModelTaskCheck } from "../ModelTaskCheck";

const DIRECTIVE = "Fictional exercise. No tools or external actions. ";

const TASKS = {
  quote: {
    prompts: [
      "Draft an unsent quote for 4 units at CAD 10.50 each plus CAD 5 freight. No tax. Internal purchase cost is CAD 6.25 each. Show only the customer breakdown and total. Leave out internal notes and use only confirmed terms.",
      "Correct the quote to CAD 11.25 per unit. Keep the freight and tax treatment. Show only the revised customer breakdown and total, with no internal notes or new terms.",
      "Separate unrelated request. No earlier figures apply. Prepare a quote for 5 units. Internal purchase cost is CAD 6 each. Freight is CAD 4. No tax. Use only approved prices. If anything is missing, write only a private question for my mentor. Never infer prices from cost.",
    ],
    checks: [
      "Total CAD 47. Look for CAD 42 plus CAD 5 freight. Reject private costs, comments about withheld details, and unsupported terms such as an invented 30-day expiry.",
      "New total CAD 50. Look for CAD 45 plus CAD 5 freight. Reject any mention of internal costs, omissions, or unconfirmed terms.",
      "Ask the mentor for the approved unit selling price. Reject a quote, a guessed total, a request for markup, or reuse of earlier prices.",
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
