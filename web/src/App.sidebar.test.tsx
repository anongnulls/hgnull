// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@nous-research/ui/hooks/use-below-breakpoint", () => ({
  useBelowBreakpoint: vi.fn(() => false),
}));
vi.mock("@/hooks/useSidebarStatus", () => ({
  useSidebarStatus: () => ({ gateway: "running", loading: false }),
}));
vi.mock("@/plugins", () => ({
  PluginSlot: () => null,
  usePlugins: () => ({ manifests: [], loading: false }),
}));
vi.mock("@/contexts/useProfileScope", () => ({
  useProfileScope: () => ({ profile: "default", setProfile: vi.fn() }),
}));
vi.mock("@/contexts/useSystemActions", () => ({
  useSystemActions: () => ({ actions: [], runAction: vi.fn() }),
}));
vi.mock("@/components/ProfileSwitcher", () => ({
  ProfileSwitcher: () => null,
}));
vi.mock("@/components/SidebarFooter", () => ({
  SidebarFooter: () => null,
}));
vi.mock("@/components/CockpitSidebarSlot", () => ({
  CockpitSidebarSlot: () => null,
}));
vi.mock("@/components/SidebarStatusStrip", () => ({
  SidebarStatusStrip: () => null,
  gatewayLine: () => "",
}));
vi.mock("@/components/AuthWidget", () => ({
  AuthWidget: () => null,
}));
vi.mock("@/components/ShellNotices", () => ({
  ShellNotices: () => null,
}));
vi.mock("@/components/ThemeSwitcher", () => ({
  ThemeSwitcher: () => null,
}));
vi.mock("@/components/LanguageSwitcher", () => ({
  LanguageSwitcher: () => null,
}));
vi.mock("@/lib/api", () => ({
  api: {
    getConfig: vi.fn().mockResolvedValue({}),
  },
}));
vi.mock("@/themes", () => ({
  useTheme: () => ({
    theme: { id: "monochrome-dark", layoutVariant: "standard" },
    setTheme: vi.fn(),
  }),
}));

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

import { useBelowBreakpoint } from "@nous-research/ui/hooks/use-below-breakpoint";
import { I18nProvider } from "@/i18n";
import App from "./App";

describe("App sidebar performance and Cmd+B shortcut", () => {
  let container: HTMLDivElement;
  let root: Root;
  let store: Map<string, string>;

  beforeEach(() => {
    store = new Map<string, string>();
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      value: {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, value: string) => {
          store.set(key, String(value));
        },
        removeItem: (key: string) => {
          store.delete(key);
        },
        clear: () => {
          store.clear();
        },
      },
    });
    vi.mocked(useBelowBreakpoint).mockReturnValue(false);
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      value: vi.fn().mockReturnValue({
        matches: true,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }),
    });
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    container?.remove();
  });

  it("renders sidebar without desktop width transition and toggles on Cmd+B", async () => {
    await act(async () => {
      root.render(
        <I18nProvider>
          <MemoryRouter initialEntries={["/config"]}>
            <App />
          </MemoryRouter>
        </I18nProvider>,
      );
    });

    const sidebar = container.querySelector("#app-sidebar");
    expect(sidebar).not.toBeNull();
    expect(sidebar!.className).not.toContain("lg:transition-[width]");
    expect(sidebar!.className).not.toContain("lg:duration-300");
    expect(sidebar!.className).not.toContain("lg:w-14");

    await act(async () => {
      document.dispatchEvent(
        new KeyboardEvent("keydown", { key: "b", metaKey: true, bubbles: true, cancelable: true }),
      );
    });
    expect(container.querySelector("#app-sidebar")!.className).toContain("lg:w-14");
    expect(localStorage.getItem("hermes-sidebar-collapsed")).toBe("true");

    await act(async () => {
      document.dispatchEvent(
        new KeyboardEvent("keydown", { key: "B", metaKey: true, bubbles: true, cancelable: true }),
      );
    });
    expect(container.querySelector("#app-sidebar")!.className).not.toContain("lg:w-14");
    expect(localStorage.getItem("hermes-sidebar-collapsed")).toBe("false");
  });

  it("toggles mobile drawer on Cmd+B below the desktop breakpoint", async () => {
    vi.mocked(useBelowBreakpoint).mockReturnValue(true);

    await act(async () => {
      root.render(
        <I18nProvider>
          <MemoryRouter initialEntries={["/config"]}>
            <App />
          </MemoryRouter>
        </I18nProvider>,
      );
    });

    const sidebar = container.querySelector("#app-sidebar");
    expect(sidebar!.className).toContain("-translate-x-full");

    await act(async () => {
      document.dispatchEvent(
        new KeyboardEvent("keydown", { key: "b", metaKey: true, bubbles: true, cancelable: true }),
      );
    });
    expect(container.querySelector("#app-sidebar")!.className).toContain("translate-x-0");
  });
});
