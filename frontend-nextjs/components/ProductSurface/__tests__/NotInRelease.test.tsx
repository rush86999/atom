import React from "react";
import { cleanup, render, screen } from "@testing-library/react";

import { useProductProfile, type ProductProfile } from "@/lib/product-profile";

import { NotInRelease } from "../NotInRelease";

jest.mock("@/lib/product-profile", () => {
  const actual = jest.requireActual("@/lib/product-profile");
  return {
    ...actual,
    useProductProfile: jest.fn(),
  };
});

const mockedUseProductProfile = useProductProfile as jest.MockedFunction<
  typeof useProductProfile
>;

const coreRoutes: Record<string, string> = {
  "/chat": "chat",
  "/documents": "documents",
  "/canvas": "canvas",
  "/agents": "agents",
  "/learning": "learning",
  "/goal-runs": "activity",
  "/settings": "settings",
  "/automations": "automations",
};

const coreCapabilities: ProductProfile["capabilities"] = {
  chat: { label: "Chat", enabled: true },
  documents: { label: "Data", enabled: true },
  canvas: { label: "Workspace", enabled: true },
  agents: { label: "Agents", enabled: true },
  learning: {
    label: "Learning",
    enabled: false,
    job: "Build durable learning loops",
  },
  activity: { label: "Activity", enabled: true },
  settings: { label: "Settings", enabled: true },
  automations: {
    label: "Automations",
    enabled: false,
    job: "Connect and run multi-step workflows",
  },
};

function makeProfile(overrides: Partial<ProductProfile> = {}): ProductProfile {
  return {
    profile: "core",
    version: "2026-10-27",
    statement: "Company data + trained agent workspace",
    capabilities: coreCapabilities,
    enabled_capabilities: [
      "chat",
      "documents",
      "canvas",
      "agents",
      "activity",
      "settings",
    ],
    deferred_capabilities: ["learning", "automations"],
    routes: coreRoutes,
    ...overrides,
  };
}

function renderWithProfile({
  pathname,
  profile,
  source,
  loading = false,
}: {
  pathname: string;
  profile: ProductProfile;
  source: "api" | "fallback";
  loading?: boolean;
}) {
  mockedUseProductProfile.mockReturnValue({
    profile,
    source,
    loading,
    isCapabilityEnabled: (capability) =>
      capability === "core" ||
      Boolean(profile.capabilities[capability]?.enabled),
    isRouteAllowed: () => true,
  });

  return render(<NotInRelease pathname={pathname} />);
}

afterEach(() => {
  cleanup();
  jest.clearAllMocks();
});

describe("NotInRelease", () => {
  it("shows workflow editor guidance for core automations from the API", () => {
    renderWithProfile({
      pathname: "/automations",
      profile: makeProfile(),
      source: "api",
    });

    expect(
      screen.getByRole("heading", {
        name: "Automations is not part of this release",
      })
    ).not.toBeNull();
    expect(
      screen.getByRole("heading", { name: "Enable the workflow editor" })
    ).not.toBeNull();
    expect(
      screen.getByText(
        /Before switching to Full, review scheduling and ingestion defaults/
      )
    ).not.toBeNull();
    expect(screen.getByText(/ATOM_PRODUCT_PROFILE=full/)).not.toBeNull();
    expect(screen.getByText(/storage upgrade guide/)).not.toBeNull();
    expect(screen.getByText(/atom-backend/)).not.toBeNull();
    expect(screen.getByText(/usual Compose file/)).not.toBeNull();
    expect(
      screen.getByText(/For a source install restart the backend/)
    ).not.toBeNull();
    expect(screen.getByText(/Topic Routing Starter/)).not.toBeNull();
    expect(screen.queryByText(/--force-recreate/)).toBeNull();
    expect(screen.queryByText(/docker compose up/)).toBeNull();
    expect(screen.queryByText(/^Deferred:/)).toBeNull();
    expect(screen.getAllByRole("link")).toHaveLength(6);
  });

  it("keeps the generic deferred message for other confirmed core capabilities", () => {
    renderWithProfile({
      pathname: "/learning",
      profile: makeProfile(),
      source: "api",
    });

    expect(
      screen.getByText(/Deferred: Build durable learning loops/)
    ).not.toBeNull();
    expect(
      screen.queryByRole("heading", { name: "Enable the workflow editor" })
    ).toBeNull();
  });

  it("does not show core setup guidance when the API reports the full profile", () => {
    renderWithProfile({
      pathname: "/automations",
      profile: makeProfile({
        profile: "full",
        statement: "Full product surface",
      }),
      source: "api",
    });

    expect(
      screen.getByText(/Deferred: Connect and run multi-step workflows/)
    ).not.toBeNull();
    expect(
      screen.queryByRole("heading", { name: "Enable the workflow editor" })
    ).toBeNull();
    expect(
      screen.getByText(/This installation is the full product surface/)
    ).not.toBeNull();
  });

  it("uses a restricted fallback with a reload retry when the profile cannot load", () => {
    const restrictedRoutes = { ...coreRoutes };
    delete restrictedRoutes["/automations"];

    renderWithProfile({
      pathname: "/automations",
      profile: makeProfile({ routes: restrictedRoutes }),
      source: "fallback",
    });

    expect(screen.queryByText(/This installation is/i)).toBeNull();
    expect(
      screen.getByText(/The release profile could not be loaded/)
    ).not.toBeNull();
    expect(
      screen.getByRole("button", { name: "Reload to retry" })
    ).not.toBeNull();
    expect(
      screen.queryByRole("heading", { name: "Enable the workflow editor" })
    ).toBeNull();

    const links = screen.getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/chat",
      "/documents",
      "/canvas",
      "/agents",
      "/goal-runs",
      "/settings",
    ]);
  });
});
