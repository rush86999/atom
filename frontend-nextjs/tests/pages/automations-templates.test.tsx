/**
 * TemplatesPage tests (pages/automations/templates.tsx, was 0% coverage)
 *
 * Covers: rendering the canonical WorkflowTemplateCatalog instead of the
 * former fake use-template action and redirect to /automations/builder.
 */

import React from "react";
import { render, screen } from "@testing-library/react";
import TemplatesPage from "@/pages/automations/templates";

const mockPush = jest.fn();

jest.mock("next/router", () => ({
  useRouter: () => ({
    push: (...args: any[]) => mockPush(...args),
    query: {},
  }),
}));

let latestCatalogProps: any = null;
jest.mock("@/components/Automations/WorkflowTemplateCatalog", () => ({
  __esModule: true,
  default: (props: any) => {
    latestCatalogProps = props;
    return <div data-testid="workflow-template-catalog">Workflow Templates</div>;
  },
}));

describe("TemplatesPage", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    latestCatalogProps = null;
  });

  test("renders the canonical WorkflowTemplateCatalog", () => {
    render(<TemplatesPage />);
    expect(screen.getByTestId("workflow-template-catalog")).toBeInTheDocument();
    expect(latestCatalogProps.heading).toBe("Workflow Templates");
    expect(latestCatalogProps.onUseTemplate).toBeUndefined();
    expect(screen.queryByTestId("template-gallery")).not.toBeInTheDocument();
  });

  test("does not perform the former fake builder redirect", () => {
    render(<TemplatesPage />);
    expect(mockPush).not.toHaveBeenCalled();
  });
});
