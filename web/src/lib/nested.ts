export function getNestedValue(obj: Record<string, unknown>, path: string): unknown {
  const parts = path.split(".");
  let cur: unknown = obj;
  for (const p of parts) {
    if (cur == null || typeof cur !== "object" || !Object.hasOwn(cur, p)) return undefined;
    cur = (cur as Record<string, unknown>)[p];
  }
  return cur;
}

// Define data properties directly. Even assigning a missing key can invoke an
// inherited setter, while existing array lengths must keep their descriptor.
function writeOwn(target: object, key: string, value: unknown): void {
  Object.defineProperty(target, key, Object.hasOwn(target, key)
    ? { value }
    : { value, writable: true, enumerable: true, configurable: true });
}

export function setNestedValue(obj: Record<string, unknown>, path: string, value: unknown): Record<string, unknown> {
  const parts = path.split(".");
  if (parts.some(key => key === "__proto__" || key === "constructor" || key === "prototype")) {
    throw new TypeError("Invalid property path");
  }
  const clone = structuredClone(obj);
  let current: object = clone;
  for (const key of parts.slice(0, -1)) {
    const child: unknown = Object.getOwnPropertyDescriptor(current, key)?.value;
    if (child !== null && typeof child === "object") {
      current = child;
    } else {
      const branch = {};
      writeOwn(current, key, branch);
      current = branch;
    }
  }
  writeOwn(current, parts[parts.length - 1], value);
  return clone;
}
