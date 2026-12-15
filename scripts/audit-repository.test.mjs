import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  inspectRepository,
  localPath,
  validateFiles,
  validateMetadata,
  validateRecipes,
  validateWorkflow,
} from "./audit-repository.mjs";

test("the checkout and public recipes match the manifests", () => { inspectRepository(); });

const metadata = ["gnull-contract", "strip-manifest", "fork-stubs-manifest"].map((name) =>
  JSON.parse(readFileSync(new URL("../" + name + ".json", import.meta.url), "utf8")),
);

test("manifests agree on the upstream and declare complete rules", () => {
  validateMetadata(...metadata);
  for (const change of [
    ([contract]) => { contract.baselineCommit = "a".repeat(12); },
    ([contract]) => { contract.historyMode = "invalid-mode"; },
    ([contract]) => { contract.commands.check = "just build"; },
    ([contract]) => { contract.refPolicy.allowSha = "true"; },
    ([contract]) => { contract.other = true; },
    ([, strip]) => { strip.upstreamBaselineTag += "-old"; },
    ([, strip]) => { strip.historyMode = "upstream-ancestry"; },
    ([, strip]) => { strip.pinnedBinaryDigests = { "bad.woff2": "not-a-sha" }; },
    ([, strip]) => { strip.bannedDependencies.js = []; },
    ([, strip]) => { delete strip.bannedDomains; },
    ([, strip]) => { strip.bannedDependencies.python = []; },
    ([, strip]) => { strip.extra = true; },
    ([, strip]) => { strip.vendoredOverrides = { pkg: false }; },
    ([, strip]) => { strip.deletePaths = strip.deletePaths.filter((p) => p !== ".vscode"); },
    ([, , stubs]) => { stubs.protectedStubs = stubs.protectedStubs.filter((p) => p !== "AGENTS.md"); },
    ([, , stubs]) => { stubs.themeOverrides[0].reason = "  "; },
    ([, , stubs]) => { delete stubs.themeOverrides[0].scope; },
    ([, , stubs]) => { stubs.themeOverrides = []; },
  ]) {
    const inputs = structuredClone(metadata);
    change(inputs);
    assert.throws(() => validateMetadata(...inputs), /Repository audit/);
  }
});

test("paths are relative to the source root", () => {
  assert.equal(localPath("packages/ui/"), "packages/ui");
  for (const file of ["", "/", "/tmp/other", "../other", "x/y/../../other", "D:\\tmp\\other", "x//file", ".git/config"]) {
    assert.throws(() => localPath(file), /Repository audit/);
  }
});

test("detects unlisted workflows, hidden editor config and nested instructions", () => {
  const valid = ["AGENTS.md", ".github/workflows/ci.yml"];
  validateFiles(valid, metadata[1]);
  for (const file of [".github/workflows/other.yaml", "src/.vscode/settings.json", "deep/path/AGENTS.md"]) {
    assert.throws(() => validateFiles([...valid, file], metadata[1]), /Repository audit/);
  }
});

const checkout = [
  "      - name: Checkout",
  "        uses: actions/checkout@" + "a".repeat(40),
  "        with:",
  "          persist-credentials: false",
];
const workflow = [
  "jobs:",
  "  verify:",
  "    runs-on: ${{ matrix.os }}",
  "    strategy:",
  "      matrix:",
  "        os: [ubuntu-24.04, macos-15]",
  "    steps:",
  ...checkout,
].join("\n");

test("checks each job, action pin and checkout separately", () => {
  validateWorkflow(workflow, "ci.yml");
  for (const input of [
    workflow.replace("ubuntu-24.04", "ubuntu-latest"),
    workflow.replace("a".repeat(40), "main"),
    workflow.replace("false", "true"),
    workflow + "\n" + checkout.slice(0, 2).join("\n"),
    workflow + "\n      - uses: actions/setup-node@v4",
    workflow + "\n  additional:\n    runs-on: macos-latest",
  ]) {
    assert.throws(() => validateWorkflow(input, "ci.yml"), /Repository audit/);
  }
});

test("check must run the full build and both verification recipes", () => {
  const recipes = Object.fromEntries(
    Object.values(metadata[0].commands).map((cmd) => [cmd.split(" ")[1], { parameters: [] }]),
  );
  recipes["sync-upstream"].parameters = [{ name: "ref", default: null }];
  recipes.check.dependencies = ["build", "audit-privacy", "test-egress"].map((recipe) => ({ recipe }));
  const dump = { recipes, aliases: {}, modules: {} };
  validateRecipes(dump);
  assert.throws(() => validateRecipes({ ...dump, aliases: { quick: {} } }), /Repository audit/);
  recipes.check.dependencies.pop();
  assert.throws(() => validateRecipes(dump), /Repository audit/);
});
