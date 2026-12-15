import { describe, expect, it } from "vitest";
import gsap, { to, utils } from "./gsap-shim";

describe("gsap-shim", () => {
  it("generates bounded random numbers with optional snapping", () => {
    for (let i = 0; i < 50; i += 1) {
      const value = utils.random(2, 5, 0.5);
      expect(value).toBeGreaterThanOrEqual(2);
      expect(value).toBeLessThanOrEqual(5);
      expect(Math.abs(value * 2 - Math.round(value * 2))).toBeLessThan(1e-9);
    }
  });

  it("tweens numeric properties and invokes callbacks", () => {
    const target = { opacity: 0 };
    let updates = 0;
    let completed = 0;

    gsap.to(target, {
      duration: 0,
      ease: "circ.out",
      opacity: 1,
      onUpdate: () => {
        updates += 1;
      },
      onComplete: () => {
        completed += 1;
      },
    });

    expect(target.opacity).toBe(1);
    expect(updates).toBe(1);
    expect(completed).toBe(1);
  });

  it("returns a kill handle", () => {
    const target = { x: 1 };
    const handle = to(target, { duration: 0, x: 3 });
    expect(typeof handle.kill).toBe("function");
    expect(target.x).toBe(3);
  });
});
