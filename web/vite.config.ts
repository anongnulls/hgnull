import { defineConfig, type Plugin } from "vite";
import babel from "@rolldown/plugin-babel";
import react, { reactCompilerPreset } from "@vitejs/plugin-react";

/** React Compiler preset scoped to modules that can actually contain
 *  components/hooks (JSX syntax or a react-ish import). The preset's default
 *  code filter matches any PascalCase/use* declaration — effectively every TS
 *  module — which made the babel pass parse the whole codebase. */
function compilerPreset() {
  const preset = reactCompilerPreset();
  return {
    ...preset,
    rolldown: {
      ...preset.rolldown,
      filter: { ...preset.rolldown.filter, code: /\/>|<\/|from\s*['"][^'"]*react/ },
    },
  };
}
import tailwindcss from "@tailwindcss/vite";
import path from "path";
import { randomBytes, timingSafeEqual } from "node:crypto";
import { fileURLToPath } from "node:url";

const configDir: string = fileURLToPath(new URL(".", import.meta.url));

const BACKEND = process.env.HGNULL_DASHBOARD_URL ?? "http://127.0.0.1:9119";

/**
 * The Vite dev server serves its own `index.html`, which carries no session
 * token: no page may, since any local process can fetch it. A dev tab signs in
 * through `hermesDevLaunch()` below. This plugin forwards the backend's other
 * bootstrap values (no credential among them). No-op in production builds.
 */
function hermesDevToken(): Plugin {
  const EMBEDDED_RE =
    /window\.__HERMES_DASHBOARD_EMBEDDED_CHAT__\s*=\s*(true|false)/;
  const INITIAL_PROFILE_RE =
    /window\.__HERMES_INITIAL_PROFILE__\s*=\s*("(?:\\.|[^"\\])*")/;

  return {
    name: "hgnull:dev-session-token",
    apply: "serve",
    async transformIndexHtml() {
      try {
        const res = await fetch(BACKEND, { headers: { accept: "text/html" } });
        const html = await res.text();
        const embeddedMatch = html.match(EMBEDDED_RE);
        const embeddedJs = embeddedMatch ? embeddedMatch[1] : "true";
        const initialProfileMatch = html.match(INITIAL_PROFILE_RE);
        const initialProfileJs = initialProfileMatch?.[1] ?? '""';
        return [
          {
            tag: "script",
            injectTo: "head",
            children:
              `window.__HERMES_DASHBOARD_EMBEDDED_CHAT__=${embeddedJs};` +
              `window.__HERMES_INITIAL_PROFILE__=${initialProfileJs};`,
          },
        ];
      } catch (err) {
        console.warn(
          `[hgnull] Dashboard at ${BACKEND} unreachable — ` +
            `start it with \`hgnull dashboard\` or set HGNULL_DASHBOARD_URL. ` +
            `(${(err as Error).message})`,
        );
      }
    },
  };
}

/**
 * The backend's session token as the developer exported it (`HGNULL_DASHBOARD_SESSION_TOKEN`). A
 * `file:<path>` value stops the dev server from starting: it serves files from disk, and a token file
 * under one of its roots would reach any caller without a ticket.
 */
function devSessionToken(): string {
  const value = process.env.HGNULL_DASHBOARD_SESSION_TOKEN ?? "";
  if (value.startsWith("file:")) {
    throw new Error(
      "HGNULL_DASHBOARD_SESSION_TOKEN is a file: path. The dev server serves files from disk and does " +
        "not read token files: export the plain token value instead.",
    );
  }
  // Match the backend's cookie quoting for provisioned values. Never let a
  // separator in the value become another cookie attribute.
  if (/[\u0100-\uffff]/.test(value)) {
    throw new Error("HGNULL_DASHBOARD_SESSION_TOKEN must be representable as an HTTP header.");
  }
  const escaped = value.replace(/[^\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]/g, (c) =>
    "\\" + c.charCodeAt(0).toString(8).padStart(3, "0"));
  return escaped === value ? value : `"${escaped}"`;
}

const DEV_LAUNCH_PATH = "/__hgnull/dev-launch";
const DEV_SESSION_PATH = "/__hgnull/dev-session";
const DEV_TICKET_TTL_MS = 60_000;

// The fragment is cleared before the exchange. Only a readiness marker
// survives in tab storage, matching launch-session.ts.
const DEV_LAUNCH_PAGE =
  '<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">' +
  '<meta name="color-scheme" content="dark light"><title>hgnull</title>' +
  '<style>body{margin:0;padding:24px;background:#fff;color:#141414;font-family:system-ui,sans-serif}' +
  '@media(prefers-color-scheme:dark){body{background:#000;color:#ebebeb}}</style>' +
  '<p id="status">Opening dashboard…</p><script>' +
  "const ticket=new URLSearchParams(location.hash.slice(1)).get('ticket')||'';" +
  "history.replaceState(null,'',location.pathname);" +
  `fetch(${JSON.stringify(DEV_SESSION_PATH)},{method:'POST',credentials:'same-origin',headers:{'X-Hgnull-Dev-Ticket':ticket}})` +
  ".then(r=>{if(!r.ok)throw new Error();" +
  "try{sessionStorage.setItem('hgnull.webapp.ready.v1:'+JSON.stringify([location.origin,'']),'1');}" +
  "catch{document.getElementById('status').textContent=" +
  "'Allow site data for this address, then restart the dev server for a new link.';return;}" +
  "location.replace('/');}).catch(()=>{document.getElementById('status').textContent=" +
  "'This dev link was already used or has expired. Restart the dev server for a new one.';});" +
  "</script>";

/**
 * Signs a dev tab in without putting the backend's token in any page or URL. At startup the dev
 * server mints a random one-use ticket and prints a launch link to the developer's terminal only
 * (never to piped output). The link's page exchanges the ticket once, within 60 seconds and from
 * this origin, for an HttpOnly cookie accepted by the backend on the proxied API and sockets.
 * The browser then opens `/`. Restart the dev server for a new
 * link. Dev server only.
 */
function hermesDevLaunch(): Plugin {
  return {
    name: "hgnull:dev-launch",
    apply: "serve",
    configureServer(server) {
      const token = devSessionToken();
      const ticket = randomBytes(64).toString("base64url");
      const expires = Date.now() + DEV_TICKET_TTL_MS;
      let spent = !token;

      server.httpServer?.once("listening", () => {
        const logger = server.config.logger;
        if (!token) {
          logger.warn("[hgnull] HGNULL_DASHBOARD_SESSION_TOKEN is not set: start the backend and this dev " +
            "server with the same token to sign a dev tab in.");
          return;
        }
        if (!process.stdout.isTTY) {
          logger.info("[hgnull] Run the dev server in a terminal for a one-use sign-in link.");
          return;
        }
        const address = server.httpServer?.address();
        const port = typeof address === "object" && address ? address.port : server.config.server.port;
        const configured = server.config.server.host;
        const host = typeof configured === "string" && !["0.0.0.0", "::"].includes(configured) ? configured : "localhost";
        logger.info(`[hgnull] Sign the dev tab in with this one-use link (valid for 60 seconds):\n` +
          `  http://${host.includes(":") ? `[${host}]` : host}:${port}${DEV_LAUNCH_PATH}#ticket=${ticket}`);
      });

      server.middlewares.use((req, res, next) => {
        const pathname = (req.url ?? "").split("?")[0];
        if (pathname === DEV_LAUNCH_PATH && req.method === "GET") {
          res.setHeader("Content-Type", "text/html; charset=utf-8");
          res.setHeader("Cache-Control", "no-store");
          res.end(DEV_LAUNCH_PAGE);
          return;
        }
        if (pathname !== DEV_SESSION_PATH) return next();
        const presented = Buffer.from(String(req.headers["x-hgnull-dev-ticket"] ?? ""));
        const expected = Buffer.from(ticket);
        const host = req.headers.host ?? "";
        const localHost = /^(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?$/i.test(host);
        const fetchSite = req.headers["sec-fetch-site"];
        const sameOrigin = req.headers.origin === `http://${host}`
          && (fetchSite === undefined || fetchSite === "same-origin" || fetchSite === "none");
        // A loopback peer only, even on a wildcard bind (--host).
        const peer = req.socket.remoteAddress ?? "";
        const loopback = peer === "::1" || /^(::ffff:)?127\./.test(peer);
        const valid = req.method === "POST" && loopback && localHost && sameOrigin && !spent && Date.now() < expires
          && presented.length === expected.length && timingSafeEqual(presented, expected);
        res.setHeader("Cache-Control", "no-store");
        if (!valid) {
          res.statusCode = 403;
          res.end();
          return;
        }
        spent = true;
        res.setHeader("Set-Cookie", `hgnull_loopback_session=${token}; Path=/; HttpOnly; SameSite=Strict`);
        res.statusCode = 204;
        res.end();
      });
    },
  };
}

export default defineConfig({
  css: {
    // Tailwind runs through its Vite plugin. Keep unrelated ancestor PostCSS
    // configs (including BOM-marked JSON) out of this build.
    postcss: { plugins: [] },
  },
  plugins: [
    react(),
    // Babel resolves the compiler preset's plugin from its cwd; builders run Vite from the
    // checkout root, where only this workspace's node_modules has it.
    babel({ cwd: configDir, presets: [compilerPreset()] }),
    tailwindcss(),
    hermesDevToken(),
    hermesDevLaunch(),
  ],
  resolve: {
    alias: {
      "@": path.resolve(configDir, "./src"),
      "@hermes/shared": path.resolve(configDir, "../apps/shared/src"),
      gsap: path.resolve(configDir, "./src/lib/gsap-shim.ts"),
    },
    // When @nous-research/ui is symlinked via `file:../../design-language`,
    // Node's module resolution would pick up shared deps from
    // design-language/node_modules/*, giving us two copies + breaking
    // hooks (useRef-of-null), webgl contexts, etc. Force everything that
    // exists in BOTH places to use the dashboard's copy.
    //
    // Don't list packages here that only exist in the DS (nanostores,
    // @nanostores/react) — Vite dedupe errors out when it can't find
    // them at the project root.
    dedupe: [
      "react",
      "react-dom",
      "@react-three/fiber",
      "@observablehq/plot",
      "three",
      "leva",
    ],
  },
  build: {
    outDir: "../hermes_cli/web_dist",
    emptyOutDir: true,
    // Shell stays a bit over Vite's 500 kB default after vendor splits;
    // page/xterm chunks load on demand. Keep a modest ceiling so a true
    // regression still warns.
    chunkSizeWarningLimit: 600,
    // Split heavy vendors so the first dashboard paint does not download
    // xterm/three/plot/etc. until a route actually needs them. Lazy page
    // imports in App.tsx create the route boundaries; these groups keep
    // shared node_modules out of every page chunk.
    rolldownOptions: {
      output: {
        codeSplitting: {
          minSize: 20_000,
          groups: [
            {
              name: "react-vendor",
              test: /node_modules[\\/](react|react-dom|scheduler|react-router|react-router)([\\/]|$)/,
            },
            {
              name: "xterm",
              test: /node_modules[\\/]@xterm[\\/]/,
            },
            {
              name: "three",
              test: /node_modules[\\/](three|@react-three)([\\/]|$)/,
            },
            {
              name: "plot",
              test: /node_modules[\\/]@observablehq[\\/]plot([\\/]|$)/,
            },
            {
              name: "motion",
              test: /node_modules[\\/](motion|framer-motion)([\\/]|$)/,
            },
            {
              name: "ui",
              test: /node_modules[\\/]@nous-research[\\/]ui([\\/]|$)/,
            },
            {
              name: "vendor",
              test: /node_modules[\\/]/,
            },
          ],
        },
      },
    },
  },
  server: {
    // Everything the dev page loads is same-origin. Vite's default CORS
    // grants every localhost port, which would let another local page read
    // this origin's responses.
    cors: false,
    proxy: {
      "/api": {
        target: BACKEND,
        ws: true,
        // No changeOrigin or Origin rewrite: the backend admits a WebSocket
        // whose Origin names the Host it was sent to, and the dev page's own
        // upgrades arrive that way however BACKEND is reached (port forwards
        // included). The backend trusts no fixed dev port.
      },
      // Same host as `hgnull dashboard` must serve these; Vite has no
      // dashboard-plugins/* files, so without this, plugin scripts 404
      // or receive index.html in dev.
      "/dashboard-plugins": BACKEND,
    },
  },
});
