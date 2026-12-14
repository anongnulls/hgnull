// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, expect, it } from "vitest";

afterEach(() => {
  delete document.documentElement.dataset.monochrome;
  document.head.replaceChildren();
  document.body.replaceChildren();
});

it("uses stronger muted ink only on raised monochrome surfaces", () => {
  const sheet = document.createElement("style");
  const css = readFileSync(resolve(import.meta.dirname, "../index.css"), "utf8");
  sheet.textContent = css.replace(/^@import.*$/gm, "");
  document.head.append(sheet);
  const dialog = document.createElement("div");
  dialog.setAttribute("role", "dialog");
  const label = document.createElement("label");
  label.className = "text-muted-foreground";
  dialog.append(label);
  document.body.append(dialog);
  const root = document.documentElement;
  const muted = (element: Element) =>
    getComputedStyle(element).getPropertyValue("--fg-muted").trim();

  for (const mode of ["dark", "light"]) {
    root.dataset.monochrome = mode;
    expect(muted(root)).toBe(mode === "dark" ? "#787878" : "#737373");
    // jsdom preserves the custom property's reference to the secondary token.
    expect(muted(label)).toBe("var(--fg-secondary)");
    delete root.dataset.monochrome;
    expect(muted(label)).toBe(muted(root));
  }
});
