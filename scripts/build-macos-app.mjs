#!/usr/bin/env node
/**
 * Builds the zero-Electron native macOS Cocoa / WKWebView `hgnull.app` bundle
 * wrapping the local `hgnull dashboard` server + monochrome web bundle, and
 * optionally copies it into an explicitly selected installation directory.
 */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

if (process.platform !== "darwin") {
  console.log("Skipping hgnull.app build on non-macOS host.");
  process.exit(0);
}

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const INSTALL = process.argv.includes("--install");
const installRoot = process.env.HGNULL_APP_INSTALL_DIR?.trim();
if (INSTALL && !installRoot) {
  throw new Error("Set HGNULL_APP_INSTALL_DIR to choose a directory for the app.");
}
const destination = INSTALL ? path.resolve(ROOT, installRoot, "hgnull.app") : null;
function requireAvailableDestination() {
  if (destination && fs.lstatSync(destination, { throwIfNoEntry: false })) {
    throw new Error(`Refusing to overwrite ${destination}. Choose a new HGNULL_APP_INSTALL_DIR.`);
  }
}
requireAvailableDestination();
const webDistIndex = path.join(ROOT, "hermes_cli", "web_dist", "index.html");
const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, "package.json"), "utf-8"));
const version = pkg.version || "1.0.1";

if (!fs.existsSync(webDistIndex)) {
  console.error(
    `FAIL: Built hgnull web bundle not found at ${path.relative(ROOT, webDistIndex)}. Run 'just build' first.`,
  );
  process.exit(1);
}

const appDir = path.join(ROOT, "dist", "hgnull.app");
const contentsDir = path.join(appDir, "Contents");
const macosDir = path.join(contentsDir, "MacOS");
const helpersDir = path.join(contentsDir, "Helpers");
const resourcesDir = path.join(contentsDir, "Resources");

fs.rmSync(appDir, { recursive: true, force: true });
fs.mkdirSync(macosDir, { recursive: true });
fs.mkdirSync(helpersDir, { recursive: true });
fs.mkdirSync(resourcesDir, { recursive: true });

// 1. Compile native Objective-C Cocoa + WKWebView shell
const mainM = path.join(ROOT, "macos", "main.m");
const appBin = path.join(macosDir, "hgnull-app");
console.log(`Compiling native macOS shell -> ${path.relative(ROOT, appBin)}`);
execFileSync(
  "clang",
  [
    "-fobjc-arc",
    "-O2",
    "-Wall",
    "-Wextra",
    "-mmacosx-version-min=14.0",
    mainM,
    "-framework",
    "Cocoa",
    "-framework",
    "WebKit",
    "-framework",
    "QuartzCore",
    "-framework",
    "Security",
    "-o",
    appBin,
  ],
  { cwd: ROOT, stdio: "inherit" },
);
execFileSync("strip", ["-x", appBin], { stdio: "inherit" });

// Keep readiness on its own pipe. stdout from CLI initialization is not a
// machine protocol, and can be redirected again during gateway imports.
const venvPy = path.join(ROOT, ".venv", "bin", "python");
if (!fs.existsSync(venvPy)) throw new Error("Missing runtime. Run 'just install' first.");
const helperScript = `#!/bin/sh
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:\${PATH:-}"
exec '${venvPy.replaceAll("'", "'\\''")}' -I -m hermes_cli.main "$@" --ready-fd 3 3>&1 1>/dev/null
`;
const bundledCli = path.join(helpersDir, "hgnull");
fs.writeFileSync(bundledCli, helperScript, "utf-8");
fs.chmodSync(bundledCli, 0o755);

// 3. Build pure monochrome macOS icon (Assets.car + hgnull.icns) via native macOS tooling
const iconBundleSrc = path.join(ROOT, "macos", "resources", "hgnull.icon");
const svgIcon = path.join(ROOT, "macos", "resources", "hgnull.svg");
let hasLiquidGlassCar = false;
let hasIcns = false;
const tmpIconDir = fs.mkdtempSync(path.join(os.tmpdir(), "hgnull-icon-"));
try {
  if (fs.existsSync(iconBundleSrc)) {
    const actoolPlist = path.join(tmpIconDir, "hgnull-actool.plist");
    try {
      execFileSync(
        "xcrun",
        [
          "actool",
          iconBundleSrc,
          "--compile",
          resourcesDir,
          "--output-format",
          "human-readable-text",
          "--notices",
          "--warnings",
          "--errors",
          "--output-partial-info-plist",
          actoolPlist,
          "--app-icon",
          "hgnull",
          "--include-all-app-icons",
          "--enable-on-demand-resources",
          "NO",
          "--development-region",
          "en",
          "--target-device",
          "mac",
          "--minimum-deployment-target",
          "14.0",
          "--platform",
          "macosx",
        ],
        { stdio: "pipe" },
      );
      hasLiquidGlassCar = fs.existsSync(path.join(resourcesDir, "Assets.car"));
      hasIcns = fs.existsSync(path.join(resourcesDir, "hgnull.icns"));
    } catch (err) {
      console.warn(
        `Warning: xcrun actool fallback (${err instanceof Error ? err.message : String(err)})`,
      );
    }
  }

  if (!hasIcns && fs.existsSync(svgIcon)) {
    execFileSync("qlmanage", ["-t", "-s", "1024", "-o", tmpIconDir, svgIcon], { stdio: "pipe" });
    const renderedPng = path.join(tmpIconDir, `${path.basename(svgIcon)}.png`);
    if (fs.existsSync(renderedPng)) {
      const iconsetDir = path.join(tmpIconDir, "hgnull.iconset");
      fs.mkdirSync(iconsetDir, { recursive: true });
      const sizes = [
        [16, "icon_16x16.png"],
        [32, "icon_16x16@2x.png"],
        [32, "icon_32x32.png"],
        [64, "icon_32x32@2x.png"],
        [128, "icon_128x128.png"],
        [256, "icon_128x128@2x.png"],
        [256, "icon_256x256.png"],
        [512, "icon_256x256@2x.png"],
        [512, "icon_512x512.png"],
        [1024, "icon_512x512@2x.png"],
      ];
      for (const [px, name] of sizes) {
        execFileSync("sips", ["-z", String(px), String(px), renderedPng, "--out", path.join(iconsetDir, name)], {
          stdio: "pipe",
        });
      }
      execFileSync("iconutil", ["-c", "icns", iconsetDir, "-o", path.join(resourcesDir, "hgnull.icns")], {
        stdio: "pipe",
      });
      hasIcns = true;
    }
  }
} catch (err) {
  console.warn(`Warning: icon generation skipped (${err instanceof Error ? err.message : String(err)})`);
} finally {
  fs.rmSync(tmpIconDir, { recursive: true, force: true });
}
const builtIcon = hasIcns || hasLiquidGlassCar;

// 3b. Bundle required license & third-party notices into Contents/Resources/
const bundledNotices = [
  [path.join(path.dirname(webDistIndex), "JAVASCRIPT_LICENSES.txt"), path.join(resourcesDir, "JAVASCRIPT_LICENSES.txt")],
  [path.join(ROOT, "LICENSE"), path.join(resourcesDir, "LICENSE")],
  [path.join(ROOT, "NOTICE"), path.join(resourcesDir, "NOTICE")],
  [path.join(ROOT, "THIRD_PARTY_LICENSES.txt"), path.join(resourcesDir, "THIRD_PARTY_LICENSES.txt")],
  [
    path.join(ROOT, "web", "public", "fonts-terminal", "JetBrainsMono-OFL.txt"),
    path.join(resourcesDir, "JetBrainsMono-OFL.txt"),
  ],
];
for (const [src, dst] of bundledNotices) {
  if (!fs.existsSync(src)) {
    throw new Error(`Missing required license/notice file for app bundle: ${path.relative(ROOT, src)}`);
  }
  fs.copyFileSync(src, dst);
}

// 4. Write hardened Info.plist (strictly local networking only)
const plist = `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleDisplayName</key>
  <string>hgnull</string>
  <key>CFBundleExecutable</key>
  <string>hgnull-app</string>
  <key>CFBundleIdentifier</key>
  <string>dev.hgnull.app</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>hgnull</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${version}</string>
  <key>CFBundleVersion</key>
  <string>${version}</string>
  ${hasIcns ? "<key>CFBundleIconFile</key>\n  <string>hgnull</string>" : ""}
  ${hasLiquidGlassCar ? "<key>CFBundleIconName</key>\n  <string>hgnull</string>" : ""}
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>NSHumanReadableCopyright</key>
  <string>Copyright (c) 2026 hgnull contributors. MIT License. See Resources/LICENSE and Resources/NOTICE.</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSSupportsAutomaticGraphicsSwitching</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsArbitraryLoads</key>
    <false/>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
</dict>
</plist>
`;
fs.writeFileSync(path.join(contentsDir, "Info.plist"), plist, "utf-8");

// 5. Ad-hoc codesign bundle & run native security self-test
const signIdentity = process.env.HGNULL_CODESIGN_IDENTITY?.trim() || "-";
execFileSync("codesign", ["--force", "--deep", "--sign", signIdentity, appDir], { stdio: "inherit" });
execFileSync(appBin, ["--self-test"], { stdio: "inherit" });
console.log(`Built native macOS app -> ${path.relative(ROOT, appDir)}`);

// Install only when explicitly requested. A broken symlink also owns its name.
if (destination) {
  const parent = path.dirname(destination);
  fs.mkdirSync(parent, { recursive: true });
  const stage = fs.mkdtempSync(path.join(parent, ".hgnull-install-"));
  try {
    const staged = path.join(stage, "hgnull.app");
    execFileSync("ditto", [appDir, staged], { stdio: "inherit" });
    requireAvailableDestination();
    fs.renameSync(staged, destination);
    console.log(`Installed ${destination}`);
  } finally {
    fs.rmSync(stage, { recursive: true, force: true });
  }
}
