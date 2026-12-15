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
