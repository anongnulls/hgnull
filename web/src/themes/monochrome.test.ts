// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { runInNewContext } from "node:vm";
import { afterEach, expect, it, vi } from "vitest";

afterEach(() => {
  delete document.documentElement.dataset.monochrome;
  document.head.replaceChildren();
  document.body.replaceChildren();
});

it("keeps decorative strokes and opacity overrides scoped to monochrome", () => {
  const css = readFileSync(resolve(import.meta.dirname, "../index.css"), "utf8");
  const sheet = document.createElement("style");
  sheet.textContent = `
    .bg-border { background: rgb(64, 64, 64); }
    .arc-border { display: block; }
    .bg-background\\/45, .bg-background\\/50 { background-color: rgb(32, 32, 32); }
    ${css.replace(/^@import.*$/gm, "")}
  `;
  document.head.append(sheet);
  document.body.innerHTML = `
    <div class="w-px h-5 bg-border mx-1"></div>
    <span class="arc-border" aria-hidden="true"></span>
    <span class="bg-background/45"></span>
    <div class="bg-background/50"></div>
    <div class="fixed inset-0" data-state="open"></div>
    <div role="alertdialog"></div>
  `;
  const [divider, arc, tile, panel, overlay] = document.body.children;
  const root = document.documentElement;
  for (const mode of ["dark", "light"]) {
    root.dataset.monochrome = mode;
    expect(getComputedStyle(divider).backgroundColor).toBe("rgba(0, 0, 0, 0)");
    expect(getComputedStyle(arc).display).toBe("none");
    expect(getComputedStyle(overlay).backdropFilter).toBe("none");
  }
  expect(getComputedStyle(tile).backgroundColor).toBe("rgba(255, 255, 255, 0.45)");
  expect(getComputedStyle(panel).backgroundColor).toBe("rgba(255, 255, 255, 0.5)");

  delete root.dataset.monochrome;
  expect(getComputedStyle(divider).backgroundColor).toBe("rgb(64, 64, 64)");
  expect(getComputedStyle(arc).display).toBe("block");
  expect(getComputedStyle(tile).backgroundColor).toBe("rgb(32, 32, 32)");
  expect(getComputedStyle(panel).backgroundColor).toBe("rgb(32, 32, 32)");
});

it("defines neutral series tokens and light white-compositing overrides strictly in monochrome", () => {
  const css = readFileSync(resolve(import.meta.dirname, "../index.css"), "utf8");
  const sheet = document.createElement("style");
  sheet.textContent = `
    .bg-background\\/20, .bg-background\\/85, .bg-background-base\\/95 { background-color: rgb(32, 32, 32); }
    ${css.replace(/^@import.*$/gm, "")}
  `;
  document.head.append(sheet);
  document.body.innerHTML = `
    <div class="bg-background/20"></div>
    <div class="bg-background/85"></div>
    <div class="bg-background-base/95"></div>
  `;
  const [b20, b85, base95] = document.body.children;
  const root = document.documentElement;
  root.dataset.monochrome = "dark";
  expect(getComputedStyle(root).getPropertyValue("--series-cache-read").trim()).toBe("var(--fg)");
  expect(getComputedStyle(root).getPropertyValue("--series-reasoning").trim()).toBe("var(--fg-secondary)");
  root.dataset.monochrome = "light";
  expect(getComputedStyle(b20).backgroundColor).toBe("rgba(255, 255, 255, 0.2)");
  expect(getComputedStyle(b85).backgroundColor).toBe("rgba(255, 255, 255, 0.85)");
  expect(getComputedStyle(base95).backgroundColor).toBe("rgba(255, 255, 255, 0.95)");
  delete root.dataset.monochrome;
  expect(getComputedStyle(root).getPropertyValue("--series-cache-read").trim()).toBe("");
  expect(getComputedStyle(b20).backgroundColor).toBe("rgb(32, 32, 32)");
});

it("keeps form hints readable on raised controls in each default mode", () => {
  const css = readFileSync(resolve(import.meta.dirname, "../index.css"), "utf8");
  const sheet = document.createElement("style");
  sheet.textContent = `
    button:disabled { opacity: 0.4; color: rgb(32, 96, 128); }
    ${css.replace(/^@import.*$/gm, "")}
  `;
  document.head.append(sheet);
  // jsdom keeps CSS variables unresolved and cannot style pseudo-elements.
  const rules = Array.from(sheet.sheet!.cssRules).filter(
    (rule): rule is CSSStyleRule => rule instanceof CSSStyleRule,
  );
  for (const selector of [
    "html[data-monochrome] :is(input, textarea)::placeholder",
    "html[data-monochrome] button:disabled",
  ]) {
    const rule = rules.find((entry) => entry.selectorText === selector);
    expect(rule?.style.color).toBe("var(--fg-secondary)");
  }
  const button = document.createElement("button");
  button.disabled = true;
  document.body.append(button);
  const root = document.documentElement;
  for (const mode of ["dark", "light"]) {
    root.dataset.monochrome = mode;
    expect(getComputedStyle(button).opacity).toBe("1");
    expect(getComputedStyle(root).getPropertyValue("--fg-secondary").trim()).toBe(
      mode === "dark" ? "#b0b0b0" : "#525252",
    );
  }
  delete root.dataset.monochrome;
  expect(getComputedStyle(button).opacity).toBe("0.4");
  expect(getComputedStyle(button).color).toBe("rgb(32, 96, 128)");
});

it("keeps a recording export error distinct until the reviewer seeks", async () => {
  const page = new DOMParser().parseFromString(
    readFileSync(
      resolve(import.meta.dirname, "../../../packages/browser-harness-gnull/browser_harness/video-template.html"),
      "utf8",
    ),
    "text/html",
  );
  const sheet = page.querySelector("style")!;
  document.head.append(sheet);
  const hud = page.getElementById("hud")!;
  const stage = page.querySelector("canvas")!;
  // The missing frame blocks export before a recorder is needed.
  const pen = new Proxy({}, { get: () => () => ({ width: 0 }) });
  Object.assign(stage, { getContext: () => pen });
  const preview = {
    document: page,
    getComputedStyle,
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    Image: class {
      onerror?: () => void;
      set src(_value: string) { this.onerror?.(); }
    },
    COMPOSITION: {
      schemaVersion: 1, frameStyle: "native", readingWpm: 380, durationBudget: 12,
      plan: ["Inspect", "Finish"], privacy: { reviewedFrames: ["1.jpg"] },
      beats: [
        { card: true, kind: "intro", dur: 5 },
        { frame: "1.jpg", route: "View", chapter: 0, dur: 1 },
        { card: true, kind: "outcome", outcomes: ["Done"], dur: 5 },
      ],
    },
  };
  const script = page.querySelector("script:not([src])")!.textContent;
  runInNewContext("var window = this;\n" + script, preview);
  await vi.waitFor(() => expect(hud.textContent).toContain("Paused"));
  const press = (key: string) => page.dispatchEvent(new KeyboardEvent("keydown", { key }));
  press("e");
  await vi.waitFor(() => expect(hud.textContent).toContain("Cannot load frame 1.jpg"));
  expect(hud.dataset.state).toBe("error");
  expect(hud.getAttribute("role")).toBe("alert");
  const rules = Array.from(sheet.sheet!.cssRules).filter(
    (rule): rule is CSSStyleRule => rule instanceof CSSStyleRule,
  );
  const selector = '#hud[data-state="error"]';
  const error = rules.find((r) => r.selectorText === selector);
  expect(error?.style.color).toBe("var(--ground)");
  expect(error?.style.backgroundColor || error?.style.background).toBe("var(--ink)");
  expect(rules.find((r) => r.selectorText === selector + "::before")?.style.content).toContain("!");
  press("ArrowRight");
  expect(hud.dataset.state).toBe("paused");
  expect(hud.hasAttribute("role")).toBe(false);
  expect(hud.textContent).toContain("0.10s");
});
