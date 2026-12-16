// The Vite dev server's own pages are fetchable by any local process: none carries the session
// token. A dev tab signs in through a one-use link the dev server prints to the developer's terminal.
import { createServer as createHttpServer, IncomingMessage, ServerResponse, type Server } from "node:http";
import { createServer as createNetServer, Socket, type AddressInfo } from "node:net";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { afterAll, beforeAll, expect, it } from "vitest";
import { createLogger, createServer, type ViteDevServer } from "vite";

// A provisioned token need not look like a generated one.
const MARKER = "dev-provisioned.session<marker>";
const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
let backend: Server;

async function startVite(
  terminal: boolean,
  { host = "127.0.0.1", port = 0, token = MARKER }: { host?: string; port?: number; token?: string } = {},
): Promise<{ vite: ViteDevServer; origin: string; printed: string[] }> {
  const printed: string[] = [];
  const logger = createLogger("info");
  logger.info = (msg) => void printed.push(msg);
  logger.warn = (msg) => void printed.push(msg);
  const wasTTY = process.stdout.isTTY;
  Object.defineProperty(process.stdout, "isTTY", { configurable: true, value: terminal });
  process.env.HGNULL_DASHBOARD_SESSION_TOKEN = token;
  try {
    const vite = await createServer({
      root: webRoot,
      configFile: path.join(webRoot, "vite.config.ts"),
      cacheDir: mkdtempSync(path.join(tmpdir(), "vite-dev-launch-")),
      customLogger: logger,
      server: { host, port, strictPort: port !== 0, watch: null, ws: false },
    });
    await vite.listen();
    const origin = `http://127.0.0.1:${(vite.httpServer!.address() as AddressInfo).port}`;
    return { vite, origin, printed };
  } finally {
    Object.defineProperty(process.stdout, "isTTY", { configurable: true, value: wasTTY });
    process.env.HGNULL_DASHBOARD_SESSION_TOKEN = MARKER;
  }
}

const printedTicket = (printed: string[]) =>
  printed.join("\n").match(/\/__hgnull\/dev-launch#ticket=([\w-]+)/)?.[1];

const redeem = (origin: string, ticket: string) =>
  fetch(`${origin}/__hgnull/dev-session`, { method: "POST", headers: { Origin: origin, "X-Hgnull-Dev-Ticket": ticket } });

function expectSessionCookie(response: Response, value = MARKER): void {
  expect(response.status).toBe(204);
  expect(response.body).toBeNull();
  expect(response.headers.get("cache-control")).toBe("no-store");
  expect(response.headers.get("set-cookie")).toBe(
    `hgnull_loopback_session=${value}; Path=/; HttpOnly; SameSite=Strict`,
  );
}

beforeAll(async () => {
  backend = createHttpServer((_req, res) => res.end("<head></head><body>backend</body>"));
  await new Promise<void>((resolve) => backend.listen(0, "127.0.0.1", resolve));
  process.env.HGNULL_DASHBOARD_SESSION_TOKEN = MARKER;
  process.env.HGNULL_DASHBOARD_URL = `http://127.0.0.1:${(backend.address() as AddressInfo).port}`;
});

afterAll(async () => {
  await new Promise((resolve) => backend?.close(resolve));
  delete process.env.HGNULL_DASHBOARD_SESSION_TOKEN;
  delete process.env.HGNULL_DASHBOARD_URL;
});

it("signs a tab in once through an HttpOnly cookie and stores only a readiness marker", async () => {
  const { vite, origin, printed } = await startVite(true);
  try {
    for (const page of ["/", "/sessions", "/__hgnull/dev-launch"]) {
      const html = await (await fetch(`${origin}${page}`)).text();
      expect(html).not.toContain(MARKER);
      expect(html).not.toContain("__HERMES_SESSION_TOKEN__");
    }
    const link = printed.join("\n").match(/http:\/\/\S+\/__hgnull\/dev-launch#ticket=[\w-]+/)?.[0];
    expect(link).toBeTruthy();
    const url = new URL(link!);
    expect(url.origin).toBe(origin);
    const ticket = new URLSearchParams(url.hash.slice(1)).get("ticket")!;
    expect(Buffer.from(ticket, "base64url").length).toBe(64);

    const post = (headers: Record<string, string>) =>
      fetch(`${origin}/__hgnull/dev-session`, { method: "POST", headers });
    expect((await post({ Origin: origin })).status).toBe(403); // no ticket
    expect((await post({ Origin: "http://evil.example", "X-Hgnull-Dev-Ticket": ticket })).status).toBe(403);
    const refused = await post({ Origin: origin, "Sec-Fetch-Site": "cross-site", "X-Hgnull-Dev-Ticket": ticket });
    expect(refused.status).toBe(403);
    expect(refused.headers.has("set-cookie")).toBe(false);
    expect((await fetch(`${origin}/__hgnull/dev-session`, { headers: { "X-Hgnull-Dev-Ticket": ticket } })).status)
      .toBe(403); // not a POST

    // The launch page's own script, as the browser runs it.
    const html = await (await fetch(`${origin}${url.pathname}`)).text();
    const script = html.match(/<script>([\s\S]*?)<\/script>/i)![1];
    const saved: Record<string, string> = {};
    let response: Response | undefined;
    let navigated = "";
    let status = "";
    runInNewContext(script, {
      URLSearchParams,
      JSON,
      history: { replaceState() {} },
      location: { origin, pathname: url.pathname, hash: url.hash, replace: (to: string) => { navigated = to; } },
      fetch: async (to: string, init: RequestInit) => {
        response = await fetch(`${origin}${to}`, {
          ...init, headers: { ...(init.headers as Record<string, string>), Origin: origin, "Sec-Fetch-Site": "same-origin" },
        });
        return response;
      },
      sessionStorage: { setItem: (key: string, value: string) => { saved[key] = value; } },
      document: { getElementById: () => ({ set textContent(value: string) { status = value; } }) },
    });
    await expect.poll(() => navigated || status).toBeTruthy();
    expect(status).toBe("");
    expect(navigated).toBe("/");
    expectSessionCookie(response!);
    expect(saved).toEqual({ [`hgnull.webapp.ready.v1:${JSON.stringify([origin, ""])}`]: "1" });

    expect((await post({ Origin: origin, "X-Hgnull-Dev-Ticket": ticket })).status).toBe(403); // one use
  } finally {
    await vite.close();
  }
}, 60_000);

it("preserves separators in provisioned credentials using backend cookie quoting", async () => {
  const { vite, origin, printed } = await startVite(true, { token: "sample; value" });
  try {
    const response = await redeem(origin, printedTicket(printed)!);
    expectSessionCookie(response, '"sample\\073\\040value"');
  } finally {
    await vite.close();
  }
}, 60_000);

it("prints no link when its output is not a terminal", async () => {
  const { vite, printed } = await startVite(false);
  try {
    expect(printed.join("\n")).not.toContain("dev-launch#ticket=");
    expect(printed.join("\n")).toContain("terminal");
  } finally {
    await vite.close();
  }
}, 60_000);

it("refuses to start with a file: token instead of serving the token file", async () => {
  // A token file the developer kept under a directory the dev server serves from disk.
  const tokenFile = path.join(webRoot, `dev-token-probe-${process.pid}.txt`);
  writeFileSync(tokenFile, `${MARKER}\n`, { mode: 0o600 });
  try {
    const port = await new Promise<number>((resolve) => {
      const probe = createNetServer().listen(0, "127.0.0.1", () => {
        const { port: free } = probe.address() as AddressInfo;
        probe.close(() => resolve(free));
      });
    });
    await expect(startVite(true, { host: "0.0.0.0", port, token: `file:${tokenFile}` }))
      .rejects.toThrow(/HGNULL_DASHBOARD_SESSION_TOKEN is a file: path.*export the plain token value/);
    // No listener came up, so nothing can serve the token file.
    await expect(fetch(`http://127.0.0.1:${port}/${path.basename(tokenFile)}`)).rejects.toThrow();
  } finally {
    rmSync(tokenFile, { force: true });
  }
}, 60_000);

it("exchanges the dev ticket only with a loopback peer", async () => {
  const { vite, origin, printed } = await startVite(true);
  try {
    const ticket = printedTicket(printed)!;
    expect(ticket).toBeTruthy();
    // Exercise the real middleware with a nonlocal peer and a valid local Host.
    // No wildcard listener or machine-specific LAN interface is required.
    const socket = new Socket();
    Object.defineProperty(socket, "remoteAddress", { value: "192.0.2.1" });
    const request = new IncomingMessage(socket);
    request.method = "POST";
    request.url = "/__hgnull/dev-session";
    request.headers = { host: new URL(origin).host, origin, "x-hgnull-dev-ticket": ticket };
    const response = new ServerResponse(request);
    const status = await new Promise<number>((resolve, reject) => {
      response.end = () => {
        resolve(response.statusCode);
        return response;
      };
      vite.middlewares(request, response, reject);
    });
    socket.destroy();
    expect(status).toBe(403);
    const local = await redeem(origin, ticket); // the refusal did not spend it
    expectSessionCookie(local);
  } finally {
    await vite.close();
  }
}, 60_000);
