import type { ITheme } from "@xterm/xterm";
import { isMonochromeTheme } from "@/themes/presets";
import type { DashboardTheme } from "@/themes/types";

type TerminalColors = Pick<DashboardTheme, "name" | "terminalBackground" | "terminalForeground">;

export const alternateTerminalForeground = "#f0e6d2";

const consolePalette = {
  black: "#000000",
  red: "#ff5f67",
  green: "#5fffb0",
  yellow: "#ffd166",
  blue: "#7aa2ff",
  magenta: "#d597ff",
  cyan: "#58e6ff",
  brightBlack: "#666666",
  brightRed: "#ff8b90",
  brightGreen: "#8dffc8",
  brightYellow: "#ffe08a",
  brightBlue: "#9dbaff",
  brightMagenta: "#e4b7ff",
  brightCyan: "#8ef0ff",
  brightWhite: "#ffffff",
};

/** Resolve the same terminal ground for the outer pane, padding and xterm. */
export function buildTerminalTheme(
  theme: TerminalColors,
  surface: "chat" | "console",
): ITheme & { background: string; foreground: string } {
  const background = theme.terminalBackground ?? "#000000";
  if (!isMonochromeTheme(theme.name)) {
    const foreground = theme.terminalForeground ?? alternateTerminalForeground;
    const base = { background, foreground, cursor: foreground, cursorAccent: background };
    // Chat inherits xterm's palette. The command console has its own ANSI colors.
    return surface === "chat"
      ? {
          ...base,
          selectionBackground: foreground.length === 7 ? `${foreground}44` : foreground,
        }
      : {
          ...base,
          ...consolePalette,
          selectionBackground: "rgba(255, 255, 255, 0.25)",
          white: foreground,
        };
  }

  const isLight = background.toLowerCase() === "#ffffff";
  const peak = isLight ? "#000000" : "#ffffff";
  const primary = isLight ? "#141414" : "#ebebeb";
  const secondary = isLight ? "#525252" : "#b0b0b0";
  const muted = isLight ? "#737373" : "#787878";

  // xterm indexes 16–231 as a 6×6×6 color cube and 232–255 as a gray ramp.
  // Keep the outside of the ramp available for backgrounds and bold ink.
  const extendedAnsi = Array.from({ length: 240 }, (_, i) => {
    if (i >= 216) {
      if (i < 220) return isLight ? "#f5f5f5" : "#0d0d0d";
      if (i < 228) return muted;
      if (i < 234) return secondary;
      return primary;
    }
    if (i === 0) return background;
    if (i === 215) return peak;
    const r = Math.floor(i / 36);
    const g = Math.floor(i / 6) % 6;
    const b = i % 6;
    return r + g + b < 6 ? secondary : primary;
  });
  return {
    background,
    foreground: primary,
    cursor: peak,
    cursorAccent: background,
    selectionBackground: peak,
    selectionForeground: background,
    black: background,
    red: primary,
    green: primary,
    yellow: secondary,
    blue: secondary,
    magenta: primary,
    cyan: secondary,
    white: primary,
    brightBlack: muted,
    brightRed: peak,
    brightGreen: peak,
    brightYellow: primary,
    brightBlue: primary,
    brightMagenta: peak,
    brightCyan: primary,
    brightWhite: peak,
    extendedAnsi,
  };
}

/**
 * CSS width for xterm font tiers.
 *
 * Prefer the terminal host's `clientWidth` — Chrome DevTools device mode often
 * keeps `window.innerWidth` at the full desktop value while the *drawn* layout
 * is phone-sized, which made us pick desktop font sizes (~14px) and look huge.
 */
export function terminalTierWidthPx(host: HTMLElement | null): number {
  if (typeof window === "undefined") return 1280;
  const fromHost = host?.clientWidth ?? 0;
  if (fromHost > 2) return Math.round(fromHost);
  const doc = document.documentElement?.clientWidth ?? 0;
  const vv = window.visualViewport;
  const inner = window.innerWidth;
  const vvw = vv?.width ?? inner;
  const layout = Math.min(inner, vvw, doc > 0 ? doc : inner);
  return Math.max(1, Math.round(layout));
}

export function terminalFontSizeForWidth(layoutWidthPx: number): number {
  if (layoutWidthPx < 300) return 7;
  if (layoutWidthPx < 360) return 8;
  if (layoutWidthPx < 420) return 9;
  if (layoutWidthPx < 520) return 10;
  if (layoutWidthPx < 720) return 11;
  if (layoutWidthPx < 1024) return 12;
  return 14;
}

export function terminalLineHeightForWidth(layoutWidthPx: number): number {
  return layoutWidthPx < 1024 ? 1.02 : 1.15;
}
