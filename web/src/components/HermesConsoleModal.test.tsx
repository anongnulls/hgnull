// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { HermesConsoleModal } from "./HermesConsoleModal";

const { socketClose, terminals, state } = vi.hoisted(() => ({
  socketClose: vi.fn(),
  terminals: [] as { options: { theme: { background: string; red: string } } }[],
  state: { theme: { name: "default", terminalBackground: "#000000" } },
}));

vi.mock("@/themes", () => ({ useTheme: () => state }));
vi.mock("@/contexts/useProfileScope", () => ({
  useProfileScope: () => ({ profile: "sample" }),
}));
vi.mock("@/lib/api", () => ({
  api: { buildWsUrl: async () => "ws://localhost/api/console" },
}));
vi.mock("@xterm/addon-fit", () => ({ FitAddon: class {} }));
vi.mock("@xterm/addon-unicode11", () => ({ Unicode11Addon: class {} }));
vi.mock("@xterm/addon-web-links", () => ({ WebLinksAddon: class {} }));
vi.mock("@xterm/xterm", () => ({
  Terminal: class {
    unicode = { activeVersion: "" };
    options;
    constructor(options: (typeof terminals)[number]["options"]) {
      this.options = options;
      terminals.push(this);
    }
    loadAddon() {}
    open() {}
    focus() {}
    onData() { return { dispose() {} }; }
    write() {}
    dispose() {}
  },
}));

afterEach(() => {
  vi.unstubAllGlobals();
});

it("changes the open console palette without dropping its connection", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  vi.stubGlobal("requestAnimationFrame", () => 1);
  vi.stubGlobal("cancelAnimationFrame", () => {});
  vi.stubGlobal("WebSocket", class { close = socketClose; });
  const root = createRoot(document.createElement("div"));
  const render = () => act(async () => {
    root.render(<HermesConsoleModal open onClose={() => {}} />);
  });
  try {
    await render();
    expect(document.querySelector('[role="dialog"] h2')?.textContent).toBe("Console");
    expect(terminals).toHaveLength(1);
    expect(terminals[0].options.theme.background).toBe("#000000");

    state.theme = { name: "midnight", terminalBackground: "#122348" };
    await render();
    expect(terminals[0].options.theme.background).toBe("#122348");
    expect(terminals[0].options.theme.red).toBe("#ff5f67");

    state.theme = { name: "light", terminalBackground: "#ffffff" };
    await render();
    expect(terminals[0].options.theme.background).toBe("#ffffff");
    expect(terminals[0].options.theme.red).toBe("#141414");
    expect(terminals).toHaveLength(1);
    expect(socketClose).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
  }
  expect(socketClose).toHaveBeenCalledOnce();
});
