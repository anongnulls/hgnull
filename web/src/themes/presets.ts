import { parseColor, THEME_PRESET_PALETTES, type ThemePresetPalette } from "@hermes/shared";
import type { DashboardTheme, ThemePalette, ThemeTypography, ThemeLayout } from "./types";

/**
 * Built-in dashboard themes.
 *
 * System and System Large follow the device. Explicit Light, Dark and all
 * other choices stay fixed until changed in the picker.
 *
 * Theme names must stay in sync with `_BUILTIN_DASHBOARD_THEMES` in
 * `hermes_cli/web_server_dashboard.py`.
 */

const SYSTEM_SANS =
  'ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
const SYSTEM_MONO =
  'ui-monospace, "SF Mono", "JetBrains Mono", Menlo, Consolas, monospace';

const DEFAULT_TYPOGRAPHY: ThemeTypography = {
  fontSans: SYSTEM_SANS,
  fontMono: SYSTEM_MONO,
  baseSize: "15px",
  lineHeight: "1.55",
  letterSpacing: "0",
};

const DEFAULT_LAYOUT: ThemeLayout = {
  radius: "0",
  density: "comfortable",
};

const ALT_LAYOUT: ThemeLayout = {
  radius: "0.5rem",
  density: "comfortable",
};

const PURE_DARK_OVERRIDES = {
  card: "#000000",
  cardForeground: "#ebebeb",
  popover: "#0d0d0d",
  popoverForeground: "#ebebeb",
  primary: "#ffffff",
  primaryForeground: "#000000",
  secondary: "#0d0d0d",
  secondaryForeground: "#ebebeb",
  muted: "#0d0d0d",
  mutedForeground: "#787878",
  accent: "rgba(255, 255, 255, 0.10)",
  accentForeground: "#ffffff",
  destructive: "#ffffff",
  destructiveForeground: "#000000",
  success: "#ebebeb",
  warning: "#b0b0b0",
  border: "transparent",
  input: "transparent",
  ring: "#ffffff",
};

const PURE_LIGHT_OVERRIDES = {
  card: "#ffffff",
  cardForeground: "#141414",
  popover: "#f5f5f5",
  popoverForeground: "#141414",
  primary: "#000000",
  primaryForeground: "#ffffff",
  secondary: "#f5f5f5",
  secondaryForeground: "#141414",
  muted: "#f5f5f5",
  mutedForeground: "#737373",
  accent: "rgba(0, 0, 0, 0.07)",
  accentForeground: "#000000",
  destructive: "#000000",
  destructiveForeground: "#ffffff",
  success: "#141414",
  warning: "#525252",
  border: "transparent",
  input: "transparent",
  ring: "#000000",
};

/**
 * Project a shared preset palette onto the dashboard's 3-slot model.
 */
export function webPresetFromShared(
  preset: ThemePresetPalette,
): Omit<ThemePalette, "noiseOpacity"> {
  const colors = preset.darkColors ?? preset.colors;
  const [r, g, b] = parseColor(colors.midground ?? colors.ring) ?? [255, 255, 255];
  return {
    background: { hex: colors.background, alpha: 1 },
    midground: { hex: colors.primary, alpha: 1 },
    foreground: { hex: "#ffffff", alpha: 0 },
    warmGlow: `rgba(${r}, ${g}, ${b}, 0.3)`,
  };
}

// ---------------------------------------------------------------------------
// Themes — Pure Monochrome defaults + switchable alternate presets
// ---------------------------------------------------------------------------

export const defaultTheme: DashboardTheme = {
  name: "default",
  label: "System",
  description: "Monochrome, matching the device appearance",
  palette: {
    background: { hex: "#000000", alpha: 1 },
    midground: { hex: "#ebebeb", alpha: 1 },
    foreground: { hex: "#ffffff", alpha: 0 },
    warmGlow: "rgba(255, 255, 255, 0)",
    noiseOpacity: 0,
  },
  typography: DEFAULT_TYPOGRAPHY,
  layout: DEFAULT_LAYOUT,
  colorOverrides: PURE_DARK_OVERRIDES,
  seriesColors: {
    inputTokenAccent: "#ffffff",
    outputTokenAccent: "#787878",
  },
  swatchColors: ["#000000", "#ebebeb", "#ffffff"],
  terminalBackground: "#000000",
  terminalForeground: "#ebebeb",
};

export const darkTheme: DashboardTheme = {
  ...defaultTheme,
  name: "dark",
  label: "Dark",
  description: "Monochrome on a black background",
};

export const lightTheme: DashboardTheme = {
  name: "light",
  label: "Light",
  description: "Monochrome on a white background",
  palette: {
    background: { hex: "#ffffff", alpha: 1 },
    midground: { hex: "#141414", alpha: 1 },
    foreground: { hex: "#000000", alpha: 0 },
    warmGlow: "rgba(0, 0, 0, 0)",
    noiseOpacity: 0,
  },
  typography: DEFAULT_TYPOGRAPHY,
  layout: DEFAULT_LAYOUT,
  colorOverrides: PURE_LIGHT_OVERRIDES,
  terminalBackground: "#ffffff",
  terminalForeground: "#141414",
  seriesColors: {
    inputTokenAccent: "#000000",
    outputTokenAccent: "#737373",
  },
  swatchColors: ["#ffffff", "#141414", "#000000"],
};

export const defaultLargeTheme: DashboardTheme = {
  ...defaultTheme,
  name: "default-large",
  label: "System Large",
  description: "Device appearance with larger text and more space",
  typography: { ...DEFAULT_TYPOGRAPHY, baseSize: "18px", lineHeight: "1.65" },
  layout: { ...DEFAULT_LAYOUT, density: "spacious" },
};

export function isMonochromeTheme(name: string): boolean {
  return name === "default" || name === "default-large" || name === "dark" || name === "light";
}

/** Never persist an OS appearance change as an explicit picker selection. */
export function resolveAppearance(theme: DashboardTheme, prefersLight: boolean): DashboardTheme {
  if (!prefersLight || (theme.name !== "default" && theme.name !== "default-large")) {
    return theme;
  }
  return {
    ...theme,
    palette: lightTheme.palette,
    colorOverrides: lightTheme.colorOverrides,
    terminalBackground: lightTheme.terminalBackground,
    terminalForeground: lightTheme.terminalForeground,
    seriesColors: lightTheme.seriesColors,
    swatchColors: lightTheme.swatchColors,
  };
}

export const midnightTheme: DashboardTheme = {
  name: "midnight",
  label: "Midnight",
  description: "Deep blue-violet with cool accents",
  palette: {
    ...webPresetFromShared(THEME_PRESET_PALETTES.midnight),
    noiseOpacity: 0.8,
  },
  typography: {
    ...DEFAULT_TYPOGRAPHY,
    fontSans: `"Inter", ${SYSTEM_SANS}`,
    fontMono: `"JetBrains Mono", ${SYSTEM_MONO}`,
    letterSpacing: "-0.005em",
  },
  layout: {
    ...ALT_LAYOUT,
    radius: "0.75rem",
  },
};

const TEAL_TYPOGRAPHY: ThemeTypography = {
  ...DEFAULT_TYPOGRAPHY,
  fontSans: `"Mona Sans", ${SYSTEM_SANS}`,
};

export const tealTheme: DashboardTheme = {
  name: "teal",
  label: "Teal",
  description: "Classic dark teal with warm accents",
  palette: {
    background: { hex: "#041c1c", alpha: 1 },
    midground: { hex: "#ffe6cb", alpha: 1 },
    foreground: { hex: "#ffffff", alpha: 0 },
    warmGlow: "rgba(255, 189, 56, 0.35)",
    noiseOpacity: 1,
  },
  typography: TEAL_TYPOGRAPHY,
  layout: ALT_LAYOUT,
  terminalBackground: "#000000",
};

export const emberTheme: DashboardTheme = {
  name: "ember",
  label: "Ember",
  description: "Warm crimson and bronze — forge vibes",
  palette: {
    ...webPresetFromShared(THEME_PRESET_PALETTES.ember),
    noiseOpacity: 1,
  },
  typography: {
    ...DEFAULT_TYPOGRAPHY,
    fontSans: `"Spectral", Georgia, "Times New Roman", serif`,
    fontMono: `"IBM Plex Mono", ${SYSTEM_MONO}`,
  },
  layout: {
    ...ALT_LAYOUT,
    radius: "0.25rem",
  },
  colorOverrides: {
    destructive: "#c92d0f",
    warning: "#f97316",
  },
};

export const monoTheme: DashboardTheme = {
  name: "mono",
  label: "Mono",
  description: "Clean grayscale — minimal and focused",
  palette: {
    ...webPresetFromShared(THEME_PRESET_PALETTES.mono),
    noiseOpacity: 0.6,
  },
  typography: {
    ...DEFAULT_TYPOGRAPHY,
    fontSans: `"IBM Plex Sans", ${SYSTEM_SANS}`,
    fontMono: `"IBM Plex Mono", ${SYSTEM_MONO}`,
  },
  layout: {
    ...ALT_LAYOUT,
    radius: "0",
  },
};

export const cyberpunkTheme: DashboardTheme = {
  name: "cyberpunk",
  label: "Cyberpunk",
  description: "Neon green on black — matrix terminal",
  palette: {
    ...webPresetFromShared(THEME_PRESET_PALETTES.cyberpunk),
    noiseOpacity: 1.2,
  },
  typography: {
    ...DEFAULT_TYPOGRAPHY,
    fontSans: `"Share Tech Mono", "JetBrains Mono", ${SYSTEM_MONO}`,
    fontMono: `"Share Tech Mono", "JetBrains Mono", ${SYSTEM_MONO}`,
  },
  layout: {
    ...ALT_LAYOUT,
    radius: "0",
  },
  colorOverrides: {
    success: "#00ff88",
    warning: "#ffd700",
    destructive: "#ff0055",
  },
};

export const roseTheme: DashboardTheme = {
  name: "rose",
  label: "Rosé",
  description: "Soft pink and warm ivory — easy on the eyes",
  palette: {
    background: { hex: "#1a0f15", alpha: 1 },
    midground: { hex: "#ffd4e1", alpha: 1 },
    foreground: { hex: "#ffffff", alpha: 0 },
    warmGlow: "rgba(249, 168, 212, 0.3)",
    noiseOpacity: 0.9,
  },
  typography: {
    ...DEFAULT_TYPOGRAPHY,
    fontSans: `"Fraunces", Georgia, serif`,
    fontMono: `"DM Mono", ${SYSTEM_MONO}`,
  },
  layout: {
    ...ALT_LAYOUT,
    radius: "1rem",
  },
};

export const blueCreamTheme: DashboardTheme = {
  name: "blue-cream",
  label: "Blue on Cream",
  description: "Vivid blue on a cream canvas",
  palette: {
    background: { hex: "#E8F2FD", alpha: 1 },
    midground: { hex: "#0053FD", alpha: 1 },
    foreground: { hex: "#170d02", alpha: 0 },
    warmGlow: "rgba(0, 83, 253, 0.12)",
    noiseOpacity: 0,
  },
  typography: TEAL_TYPOGRAPHY,
  layout: ALT_LAYOUT,
  terminalBackground: "#f5f8fc",
  terminalForeground: "#170d02",
  seriesColors: {
    inputTokenAccent: "#001934",
    outputTokenAccent: "#0053fd",
  },
  swatchColors: ["#170d02", "#0053FD", "#E8F2FD"],
};

export const tealLargeTheme: DashboardTheme = {
  ...tealTheme,
  name: "teal-large",
  label: "Teal Large",
  description: "Teal with larger text and more space",
  typography: { ...TEAL_TYPOGRAPHY, baseSize: "18px", lineHeight: "1.65" },
  layout: { ...ALT_LAYOUT, density: "spacious" },
};

export const BUILTIN_THEMES: Record<string, DashboardTheme> = {
  default: defaultTheme,
  "default-large": defaultLargeTheme,
  light: lightTheme,
  dark: darkTheme,
  teal: tealTheme,
  "teal-large": tealLargeTheme,
  "blue-cream": blueCreamTheme,
  midnight: midnightTheme,
  ember: emberTheme,
  mono: monoTheme,
  cyberpunk: cyberpunkTheme,
  rose: roseTheme,
};
