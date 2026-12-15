// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";

import { hasLaunchSession, dropLaunchSession } from "./launch-session";

const key = (basePath: string) =>
  `hgnull.webapp.ready.v1:${JSON.stringify([window.location.origin, basePath])}`;

afterEach(() => {
  window.sessionStorage.clear();
  delete window.__HGNULL_SESSION_READY__;
});

describe("launch-session", () => {
  it("leaves a tab without a launch-link credential signed out", () => {
    expect(hasLaunchSession("")).toBe(false);
    expect(window.__HGNULL_SESSION_READY__).toBeUndefined();
  });

  it("reads only the readiness marker the launch page left for this origin and base path", () => {
    window.sessionStorage.setItem(key("/app"), "1");
    expect(hasLaunchSession("")).toBe(false);
    expect(hasLaunchSession("/app")).toBe(true);
    expect(window.__HGNULL_SESSION_READY__).toBeUndefined();
    window.sessionStorage.setItem(key("/app"), "unexpected");
    expect(hasLaunchSession("/app")).toBe(false);
  });

  it("forgets a refused credential so the next load asks for a new link", () => {
    window.sessionStorage.setItem(key(""), "1");
    dropLaunchSession("");
    expect(hasLaunchSession("")).toBe(false);
  });
});
