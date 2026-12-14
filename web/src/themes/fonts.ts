/**
 * Curated local UI-font catalog for the hgnull dashboard font override.
 *
 * All choices resolve strictly to locally installed or system fonts with zero
 * remote webfont requests. Keeping the ids in sync with `_FONT_CHOICES` in
 * `hermes_cli/web_server.py` preserves config compatibility.
 */

const SYSTEM_SANS =
  'ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
const SYSTEM_MONO =
  'ui-monospace, "SF Mono", "JetBrains Mono", Menlo, Consolas, monospace';
const SYSTEM_SERIF =
  'ui-serif, Georgia, Cambria, "Times New Roman", Times, serif';

export type FontCategory = "sans" | "serif" | "mono";

export interface FontChoice {
  /** Stable id persisted in config / localStorage. */
  id: string;
  /** Human-readable label shown in the picker. */
  label: string;
  /** Rough grouping for the picker. */
  category: FontCategory;
  /** CSS font-family stack applied to `--theme-font-sans` (+ display). */
  stack: string;
  /** Unused in zero-egress mode; kept optional for type compatibility. */
  fontUrl?: string;
}

/** Sentinel id meaning "no override — use the active theme's font". */
export const THEME_DEFAULT_FONT_ID = "theme";

/**
 * Local-only font catalog. Every entry resolves locally with a system fallback
 * and triggers zero external network requests.
 */
export const FONT_CHOICES: FontChoice[] = [
  // ── System (zero network fetch) ────────────────────────────────────────
  { id: "system-sans", label: "System Sans", category: "sans", stack: SYSTEM_SANS },
  { id: "system-serif", label: "System Serif", category: "serif", stack: SYSTEM_SERIF },
  { id: "system-mono", label: "System Mono", category: "mono", stack: SYSTEM_MONO },

  // ── Sans (local installed fallback -> system sans) ─────────────────────
  {
    id: "inter",
    label: "Inter (Local)",
    category: "sans",
    stack: `"Inter", ${SYSTEM_SANS}`,
  },
  {
    id: "ibm-plex-sans",
    label: "IBM Plex Sans (Local)",
    category: "sans",
    stack: `"IBM Plex Sans", ${SYSTEM_SANS}`,
  },
  {
    id: "work-sans",
    label: "Work Sans (Local)",
    category: "sans",
    stack: `"Work Sans", ${SYSTEM_SANS}`,
  },
  {
    id: "atkinson-hyperlegible",
    label: "Atkinson Hyperlegible (Local)",
    category: "sans",
    stack: `"Atkinson Hyperlegible", ${SYSTEM_SANS}`,
  },
  {
    id: "dm-sans",
    label: "DM Sans (Local)",
    category: "sans",
    stack: `"DM Sans", ${SYSTEM_SANS}`,
  },

  // ── Serif (local installed fallback -> system serif) ───────────────────
  {
    id: "spectral",
    label: "Spectral (Local)",
    category: "serif",
    stack: `"Spectral", ${SYSTEM_SERIF}`,
  },
  {
    id: "fraunces",
    label: "Fraunces (Local)",
    category: "serif",
    stack: `"Fraunces", ${SYSTEM_SERIF}`,
  },
  {
    id: "source-serif",
    label: "Source Serif 4 (Local)",
    category: "serif",
    stack: `"Source Serif 4", ${SYSTEM_SERIF}`,
  },

  // ── Mono (bundled / local installed fallback -> system mono) ───────────
  {
    id: "jetbrains-mono",
    label: "JetBrains Mono",
    category: "mono",
    stack: `"JetBrains Mono", ${SYSTEM_MONO}`,
  },
  {
    id: "ibm-plex-mono",
    label: "IBM Plex Mono (Local)",
    category: "mono",
    stack: `"IBM Plex Mono", ${SYSTEM_MONO}`,
  },
  {
    id: "space-mono",
    label: "Space Mono (Local)",
    category: "mono",
    stack: `"Space Mono", ${SYSTEM_MONO}`,
  },
];

const FONT_BY_ID: Record<string, FontChoice> = Object.fromEntries(
  FONT_CHOICES.map((f) => [f.id, f]),
);

/** Look up a font choice by id. Returns undefined for the theme-default
 *  sentinel and for any unknown id. */
export function getFontChoice(id: string | null | undefined): FontChoice | undefined {
  if (!id || id === THEME_DEFAULT_FONT_ID) return undefined;
  return FONT_BY_ID[id];
}

/** Whether an id refers to a real catalog font (vs. theme-default/unknown). */
export function isOverrideFont(id: string | null | undefined): boolean {
  return getFontChoice(id) !== undefined;
}
