// Read and validate repository data without loading any workflow or project code.
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const verbs = {
  install: "install",
  build: "build",
  auditPrivacy: "audit-privacy",
  testEgress: "test-egress",
  syncUpstream: "sync-upstream",
  check: "check",
};
const project = "hgnull";
const upstream = "NousResearch/hermes-agent";
const tagPattern = String.raw`^v[0-9]{4}\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$`;
const excluded = [
  ".agents", ".claude", ".cursor", ".cursorrules", ".codex", ".opencode", ".gemini",
  ".vscode", ".zed", "CLAUDE.md", ".github/copilot-instructions.md",
];

function requireThat(ok, message) {
  if (!ok) throw new Error("Repository audit: " + message);
}

function text(value, field) {
  requireThat(typeof value === "string" && value.trim() !== "", "missing or empty " + field);
}

function record(value, field, keys) {
  requireThat(value !== null && typeof value === "object" && !Array.isArray(value), "invalid " + field);
  if (keys) {
    requireThat(Object.keys(value).every((key) => keys.includes(key)), "unexpected field in " + field);
  }
  if (Object.hasOwn(value, "$schema")) text(value.$schema, field + ".$schema");
}

function strings(items, field, min = 1) {
  requireThat(Array.isArray(items) && items.length >= min, "missing or empty " + field);
  items.forEach((value) => text(value, field));
  requireThat(new Set(items).size === items.length, "duplicate entry in " + field);
}

export function localPath(value) {
  text(value, "path");
  const relative = value.replace(/\/$/, "");
  requireThat(
    !/[\\:\u0000-\u001f]/.test(relative) &&
      relative.split("/").every((part) => part && ![".", "..", ".git"].includes(part)),
    "invalid relative path",
  );
  return relative;
}

function sourcePath(value, directoryAllowed = false) {
  const relative = localPath(value);
  const absolute = path.join(root, relative);
  const info = fs.lstatSync(absolute, { throwIfNoEntry: false });
  requireThat(
    info && ((info.isFile() && info.size > 0) || (directoryAllowed && info.isDirectory())) &&
      fs.realpathSync(absolute) === absolute,
    "missing or linked source path " + relative,
  );
  return absolute;
}

function read(relative) {
  return fs.readFileSync(sourcePath(relative), "utf8");
}

export function validateMetadata(contract, strip, stubs) {
  record(contract, "contract", [
    "$schema", "schemaVersion", "name", "envPrefix", "upstreamRepo", "upstreamUrl",
    "baselineTag", "baselineCommit", "historyMode", "stack", "distributionPolicy", "tagFormat",
    "refPolicy", "securityModules", "commands",
  ]);
  requireThat(contract.schemaVersion === 2 && contract.name === project &&
    contract.envPrefix === project.toUpperCase() && contract.distributionPolicy === "source-only",
    "unexpected product identity, version or distribution policy");
  if (Object.hasOwn(contract, "historyMode")) {
    requireThat(
      contract.historyMode === "scrubbed-baseline" || contract.historyMode === "upstream-ancestry",
      "invalid historyMode",
    );
  }
  for (const key of ["stack", "baselineTag", "upstreamRepo", "upstreamUrl", "baselineCommit"]) {
    text(contract[key], key);
  }
  requireThat(contract.upstreamRepo === upstream &&
    contract.upstreamUrl === "https://github.com/" + contract.upstreamRepo + ".git" &&
    /^[a-f0-9]{40}$/.test(contract.baselineCommit), "invalid upstream metadata");
  requireThat(contract.tagFormat === "v<upstream>-" + project + ".<n>", "unexpected tag format");
  record(contract.refPolicy, "refPolicy", ["tagRegex", "shaRegex", "allowSha"]);
  requireThat(contract.refPolicy.tagRegex === tagPattern &&
    contract.refPolicy.shaRegex === "^[0-9a-fA-F]{40}$" &&
    contract.refPolicy.allowSha === true, "invalid upstream ref policy");
  strings(contract.securityModules, "securityModules");
  record(contract.commands, "commands", Object.keys(verbs));
  for (const [key, verb] of Object.entries(verbs)) {
    const expected = "just " + verb + (key === "syncUpstream" ? " <ref>" : "");
    requireThat(contract.commands[key] === expected, "invalid command " + key);
  }

  record(strip, "strip manifest", [
    "$schema", "version", "upstreamRepo", "upstreamBaselineTag", "upstreamBaselineCommit",
    "historyMode", "description", "deletePaths", "deleteWorkflowGlobs", "preserveWorkflows",
    "bannedDependencies", "vendoredOverrides", "bannedDomains", "bannedPathPatterns",
    "pinnedBinaryDigests", "devOnlyLockfileAllowlist", "allowedWeakCopyleft",
    "allowedSourceOnlyExternalDeps", "allowedOAuthClientIds", "allowedVendorDirs",
    "requiredDistNotices", "overriddenNoopDependencies", "explicitNetworkActions", "overrides",
  ]);
  requireThat(strip.version === 2 && strip.upstreamRepo === contract.upstreamRepo &&
    strip.upstreamBaselineTag === contract.baselineTag &&
    strip.upstreamBaselineCommit === contract.baselineCommit, "inconsistent upstream baseline");
  if (Object.hasOwn(strip, "historyMode")) {
    requireThat(
      strip.historyMode === "scrubbed-baseline" || strip.historyMode === "upstream-ancestry",
      "invalid strip historyMode",
    );
    if (Object.hasOwn(contract, "historyMode")) {
      requireThat(strip.historyMode === contract.historyMode, "historyMode mismatch");
    }
  }
  if (Object.hasOwn(strip, "pinnedBinaryDigests")) {
    record(strip.pinnedBinaryDigests, "pinnedBinaryDigests");
    for (const [rel, digest] of Object.entries(strip.pinnedBinaryDigests)) {
      localPath(rel);
      requireThat(typeof digest === "string" && /^[0-9a-f]{64}$/.test(digest), "invalid pinnedBinaryDigests SHA-256 for " + rel);
    }
  }
  text(strip.description, "strip description");
  for (const key of ["deletePaths", "bannedDomains", "deleteWorkflowGlobs", "preserveWorkflows"]) {
    strings(strip[key], key);
  }
  for (const key of ["devOnlyLockfileAllowlist", "allowedWeakCopyleft", "allowedOAuthClientIds", "allowedVendorDirs", "requiredDistNotices"]) {
    if (Object.hasOwn(strip, key)) {
      strings(strip[key], key, 0);
    }
  }
  if (Object.hasOwn(strip, "vendoredOverrides")) {
    record(strip.vendoredOverrides, "vendoredOverrides");
    for (const [name, value] of Object.entries(strip.vendoredOverrides)) {
      text(name, "vendoredOverrides");
      text(value, "vendoredOverrides." + name);
    }
  }
  const deps = strip.bannedDependencies;
  record(deps, "bannedDependencies", ["js", "python"]);
  strings(deps.js, "bannedDependencies.js");
  strings(deps.python, "bannedDependencies.python");
  for (const name of excluded) {
    requireThat(strip.deletePaths.includes(name), "missing delete rule for " + name);
  }
  requireThat(strip.preserveWorkflows.includes(".github/workflows/ci.yml"), "missing CI workflow");

  record(stubs, "stubs", [
    "$schema", "version", "description", "protectedStubs", "preserveUntouched", "themeOverrides",
  ]);
  requireThat(Number.isInteger(stubs.version) && stubs.version >= 1, "invalid stub manifest version");
  text(stubs.description, "stubs description");
  strings(stubs.protectedStubs, "protectedStubs");
  if (Object.hasOwn(stubs, "preserveUntouched")) strings(stubs.preserveUntouched, "preserveUntouched", 0);
  requireThat(stubs.protectedStubs.includes("AGENTS.md"), "root instructions are unprotected");
  requireThat(Array.isArray(stubs.themeOverrides) && stubs.themeOverrides.length > 0, "missing theme overrides");
  for (const item of stubs.themeOverrides) {
    record(item, "theme override", ["path", "reason", "scope"]);
    localPath(item.path);
    text(item.reason, "theme override reason");
    text(item.scope, "theme override scope");
  }
}

export function validateRecipes(dump) {
  record(dump.recipes, "recipes", Object.values(verbs));
  requireThat(Object.keys(dump.aliases).length === 0 && Object.keys(dump.modules).length === 0,
    "unexpected aliases or modules");
  for (const name of Object.values(verbs)) {
    const recipe = dump.recipes[name];
    requireThat(recipe && !recipe.private, "missing public recipe " + name);
    const params = recipe.parameters;
    const valid = name === "sync-upstream"
      ? params.length === 1 && params[0].name === "ref" && params[0].default === null
      : params.length === 0;
    requireThat(valid, "unexpected parameters for " + name);
  }
  const chain = dump.recipes.check.dependencies.map((dep) => dep.recipe);
  requireThat(chain.join(" ") === "build audit-privacy test-egress", "incomplete check recipe");
}

// Only accept the block layout used by the workflows. Check each checkout
// separately, and resolve the OS matrix inside its own job.
export function validateWorkflow(contents, file) {
  const fail = (ok, why) => requireThat(ok, file + " " + why);
  const lines = contents.split(/\r?\n/).map((line) => line.replace(/(?:^|\s)#.*$/, "").trimEnd()).filter(Boolean);
  const jobs = lines.indexOf("jobs:");
  fail(jobs >= 0 && lines.length > jobs + 1, "missing jobs");
  const runners = new Set(["ubuntu-24.04", "macos-15"]);
  const starts = [];
  for (const [i, line] of lines.entries()) {
    if (i <= jobs) continue;
    if (/^  [A-Za-z_][\w-]*:$/.test(line)) starts.push(i);
    else fail(/^    \S|^     /.test(line), "unsupported jobs layout");
    if (/\buses\s*["']?\s*:/.test(line)) {
      fail(/^      (?:- |  )uses: [\w.-]+\/[\w./-]+@[0-9a-f]{40}$/i.test(line),
        "actions must use full commit SHAs");
      fail(!/uses: actions\/upload-artifact@/i.test(line), "build artifact upload is disabled");
    }
  }
  fail(starts[0] === jobs + 1, "unsupported job declaration");
  for (const [n, start] of starts.entries()) {
    const job = lines.slice(start + 1, starts[n + 1]);
    const platforms = job.filter((line) => /^    runs-on: /.test(line));
    fail(platforms.length === 1, "expected one pinned runner per job");
    const platform = platforms[0].slice("    runs-on: ".length);
    if (platform === "${{ matrix.os }}") {
      const matrix = job.indexOf("      matrix:");
      fail(matrix > 0 && /^        os: \[.+\]$/.test(job[matrix + 1]) &&
        !job.some((line) => /^        include:/.test(line)), "unsupported OS matrix");
      const os = job[matrix + 1].slice("        os: [".length, -1).split(",");
      fail(os.every((item) => runners.has(item.trim())), "unpinned OS matrix");
    } else {
      fail(runners.has(platform), "unpinned runner");
    }
    const steps = job.indexOf("    steps:");
    fail(steps >= 0, "missing steps");
    let checkouts = 0;
    for (let i = steps + 1; i < job.length; i++) {
      if (!/uses: actions\/checkout@/i.test(job[i])) continue;
      checkouts++;
      const block = [];
      for (let j = i + 1; j < job.length && job[j].startsWith("        "); j++) block.push(job[j]);
      const withIndex = block.indexOf("        with:");
      const flag = block.indexOf("          persist-credentials: false");
      fail(withIndex >= 0 && flag > withIndex &&
        block.slice(withIndex + 1, flag).every((line) => line.startsWith("          ")),
        "checkout must disable credential persistence");
    }
    fail(checkouts > 0, "missing checkout step");
  }
}

export function validateFiles(files, strip) {
  requireThat(files.includes("AGENTS.md"), "root instructions missing from checkout");
  for (const file of files) {
    if (file !== "AGENTS.md") {
      requireThat(!/(?:^|\/)(?:AGENTS|CLAUDE)\.md$/i.test(file), "unexpected instruction file " + file);
    }
    requireThat(!/(?:^|\/)\.(?:agents|claude|cursor|cursorrules|codex|opencode|gemini|vscode|zed)(?:\/|$)/i.test(file),
      "unexpected editor configuration " + file);
    requireThat(!file.startsWith(".github/") || strip.preserveWorkflows.includes(file),
      "unlisted .github file " + file);
  }
}

export function inspectRepository() {
  const contract = JSON.parse(read("gnull-contract.json"));
  const strip = JSON.parse(read("strip-manifest.json"));
  const stubs = JSON.parse(read("fork-stubs-manifest.json"));
  validateMetadata(contract, strip, stubs);
  for (const entry of strip.deletePaths) {
    const name = localPath(entry);
    requireThat(!fs.lstatSync(path.join(root, name), { throwIfNoEntry: false }), "path still present " + name);
  }
  for (const entry of [...stubs.protectedStubs, ...(stubs.preserveUntouched ?? [])]) sourcePath(entry, true);
  for (const file of contract.securityModules) sourcePath(file);
  for (const item of stubs.themeOverrides) sourcePath(item.path);
  for (const file of strip.preserveWorkflows) {
    requireThat(/^\.github\/workflows\/[\w.-]+\.ya?ml$/.test(file) &&
      !/\/release\.ya?ml$/i.test(file), "invalid workflow path");
    validateWorkflow(read(file), file);
  }
  const options = { cwd: root, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 };
  const names = execFileSync("git", ["ls-files", "-z", "--cached", "--others", "--exclude-standard"], options);
  const files = names.split("\0").filter((file) =>
    file && fs.lstatSync(path.join(root, file), { throwIfNoEntry: false }));
  validateFiles(files, strip);
  for (const file of fs.readdirSync(path.join(root, ".github/workflows"))) {
    requireThat(strip.preserveWorkflows.includes(".github/workflows/" + file), "unlisted workflow " + file);
  }
  sourcePath("Justfile");
  validateRecipes(JSON.parse(execFileSync("just", ["--dump", "--dump-format", "json"], options)));
  console.log("Repository metadata, recipes and workflows checked (" + files.length + " paths).");
  return { contract, strip, stubs, files };
}

if (process.argv[1] && path.resolve(process.argv[1]) === import.meta.filename) inspectRepository();
