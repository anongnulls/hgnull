import { expect, it } from "vitest";

import { getNestedValue, setNestedValue } from "./nested";

it("updates only own settings on the copy", () => {
  const input = { appearance: { dark: false } };
  const output = setNestedValue(input, "appearance.dark", true);
  expect(getNestedValue(output, "appearance.dark")).toBe(true);
  expect(input.appearance.dark).toBe(false);
  expect(getNestedValue({}, "toString")).toBeUndefined();
});

it("rejects prototype paths before traversing the object", () => {
  for (const key of ["__proto__.flag", "nested.constructor.prototype.flag", "nested.__proto__"]) {
    expect(() => setNestedValue({}, key, true)).toThrow(TypeError);
  }
  expect(Object.hasOwn(Object.prototype, "flag")).toBe(false);
});

it("creates own entries without consulting inherited accessors", () => {
  const input = { settings: new Map() };
  const branch = setNestedValue(input, "settings.size.flag", true);
  expect(getNestedValue(branch, "settings.size.flag")).toBe(true);
  const leaf = setNestedValue(input, "settings.size", 3);
  expect(getNestedValue(leaf, "settings.size")).toBe(3);
  expect(input.settings.size).toBe(0);
});

it("retains sibling data while filling missing and scalar branches", () => {
  const input = { rows: [{ mode: "light", flags: null }] };
  const output = setNestedValue(input, "rows.0.flags.enabled", true);
  expect(output).toEqual({ rows: [{ mode: "light", flags: { enabled: true } }] });
  expect(input.rows[0].flags).toBeNull();
});

it("keeps array length semantics", () => {
  const output = setNestedValue({ rows: [1, 2, 3] }, "rows.length", 1);
  expect(output.rows).toEqual([1]);
});
