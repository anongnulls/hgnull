/**
 * A successful handoff sets an HttpOnly cookie. The browser sends it on API
 * calls and socket upgrades. This tab's marker only controls the launch UI.
 */
declare global {
  interface Window {
    __HGNULL_SESSION_READY__?: boolean;
  }
}

// The dashboard can be served at the root of its host or under a URL prefix when reverse-proxied.
// The Python backend injects ``window.__HERMES_BASE_PATH__`` into index.html from the incoming
// ``X-Forwarded-Prefix`` header so the SPA can address its own URLs without a rebuild. Empty string
// means "served at root".
export function readBasePath(): string {
  if (typeof window === "undefined") return "";
  const raw = window.__HERMES_BASE_PATH__ ?? "";
  if (!raw) return "";
  const withLead = raw.startsWith("/") ? raw : `/${raw}`;
  return withLead.replace(/\/+$/, "");
}

function launchSessionKey(basePath: string): string {
  return `hgnull.webapp.ready.v1:${JSON.stringify([window.location.origin, basePath])}`;
}

/** The server must still authenticate the cookie for every protected request. */
export function hasLaunchSession(basePath: string = readBasePath()): boolean {
  if (typeof window === "undefined") return false;
  if (window.__HGNULL_SESSION_READY__ === true) return true;
  try {
    return window.sessionStorage.getItem(launchSessionKey(basePath)) === "1";
  } catch {
    return false;
  }
}

/** A refused or expired cookie needs a fresh launch link. */
export function dropLaunchSession(basePath: string = readBasePath()): void {
  if (typeof window === "undefined") return;
  delete window.__HGNULL_SESSION_READY__;
  try {
    window.sessionStorage.removeItem(launchSessionKey(basePath));
  } catch {
    /* Storage unavailable. */
  }
}
