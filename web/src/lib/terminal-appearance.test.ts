import { describe, expect, it } from "vitest";
import { buildTerminalTheme } from "./terminal-appearance";
import { BUILTIN_THEMES } from "@/themes/presets";

describe.each(["console", "chat"] as const)("%s terminal colors", (surface) => {
  it.each([
    ["default", "#000000", "#ebebeb", "#ffffff"],
    ["default-large", "#000000", "#ebebeb", "#ffffff"],
    ["light", "#ffffff", "#141414", "#000000"],
  ])("paints %s with neutral ANSI colors and solid selection", (name, background, foreground, peak) => {
    const theme = buildTerminalTheme(BUILTIN_THEMES[name], surface);
    expect(theme).toMatchObject({
      background,
      foreground,
      cursor: peak,
      cursorAccent: background,
      selectionBackground: peak,
      selectionForeground: background,
    });
    expect(theme.extendedAnsi).toHaveLength(240);
    for (const color of Object.values(theme).flat()) {
      expect(color).toMatch(/^#([0-9a-f]{2})\1\1$/i);
    }
  });

  it("uses the selected theme even if the terminal background is white", () => {
    const theme = buildTerminalTheme({
      name: "custom",
      terminalBackground: "#ffffff",
      terminalForeground: "#21556a",
    }, surface);
    expect(theme).toMatchObject({
      background: "#ffffff",
      foreground: "#21556a",
      cursor: "#21556a",
      cursorAccent: "#ffffff",
    });
    expect(theme.extendedAnsi).toBeUndefined();
    expect(theme.selectionForeground).toBeUndefined();
    if (surface === "console") {
      expect(theme.red).toBe("#ff5f67");
      expect(theme.white).toBe("#21556a");
    } else {
      expect(theme.red).toBeUndefined();
      expect(theme.selectionBackground).toBe("#21556a44");
    }
  });

  it("preserves non-white custom backgrounds and alternate defaults", () => {
    const dark = buildTerminalTheme(BUILTIN_THEMES.default, surface);
    const custom = buildTerminalTheme({
      name: "custom",
      terminalBackground: "#f5f8fc",
      terminalForeground: "#170d02",
    }, surface);
    expect(custom.background).toBe("#f5f8fc");
    expect(custom.foreground).toBe("#170d02");
    for (const name of ["midnight", "ember"]) {
      const theme = buildTerminalTheme(BUILTIN_THEMES[name], surface);
      expect(theme.foreground).toBe("#f0e6d2");
      expect(theme.cursor).toBe(theme.foreground);
      expect(theme.extendedAnsi).toBeUndefined();
    }
    expect(buildTerminalTheme(BUILTIN_THEMES.default, surface)).toEqual(dark);
  });
});
