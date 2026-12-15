#!/usr/bin/env node
// Self-contained TUI compiler. Dependencies must already be prepared.
import { cpSync, readFileSync, writeFileSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { resolve, join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { frontendArgs, isMain, productOutput, publishDirectory, repoRoot, withProduct, workspaceTool } from './frontend-common.mjs'
import { writeNotices } from './notices.mjs'
import { recordProduct, buildInputs } from './freshness.mjs'

// `react-devtools-core` is only imported when DEV=true at runtime (Ink dev
// mode). Stub it out so the bundle doesn't carry the dep.
const stubDevtools = {
  name: 'stub-react-devtools-core',
  setup(b) {
    b.onResolve({ filter: /^react-devtools-core$/ }, args => ({
      path: args.path,
      namespace: 'stub-devtools'
    }))
    b.onLoad({ filter: /.*/, namespace: 'stub-devtools' }, () => ({
      contents: 'export default { initialize() {}, connectToDevTools() {} }',
      loader: 'js'
    }))
    b.onLoad({ filter: /ink[\\/]build[\\/]devtools\.js$/ }, () => ({
      contents: 'export {};',
      loader: 'js'
    }))
    b.onLoad({ filter: /ink[\\/]build[\\/]reconciler\.js$/ }, args => {
      const src = readFileSync(args.path, 'utf8')
      const patched = src
        .replace("await import('./devtools.js');", 'void 0;')
        .replace(/await\s+loadPackageJson\(\)/g, '({ name: "ink", version: "8.0.0" })')
      return { contents: patched, loader: 'js', resolveDir: resolve(args.path, '..') }
    })
  }
}

// Official `yoga-layout` uses top-level `await loadYoga()` in its default
// entry point, which forces esbuild to emit async `__esm` wrappers. Load the
// exact same MIT WASM module synchronously via `WebAssembly.Module` +
// `WebAssembly.Instance` so the TUI bundle stays 100% synchronous.
const syncYogaLayout = {
  name: 'sync-yoga-layout',
  setup(b) {
    b.onLoad({ filter: /yoga-layout[\\/]dist[\\/]src[\\/]index\.js$/ }, args => {
      const wasmLoaderPath = resolve(args.path, '../../binaries/yoga-wasm-base64-esm.js')
      const wasmSource = readFileSync(wasmLoaderPath, 'utf8')
      const match = /data:application\/octet-stream;base64,([A-Za-z0-9+/=]+)/.exec(wasmSource)
      if (!match) {
        return null
      }
      const contents = [
        "import loadYogaImpl from '../binaries/yoga-wasm-base64-esm.js';",
        "import wrapAssembly from './wrapAssembly.js';",
        `const __yogaWasmMod = new WebAssembly.Module(Buffer.from(${JSON.stringify(match[1])}, 'base64'));`,
        'const __yogaArg = {',
        '  instantiateWasm(imports, receiveInstance) {',
        '    const inst = new WebAssembly.Instance(__yogaWasmMod, imports);',
        '    receiveInstance(inst, __yogaWasmMod);',
        '    return inst.exports;',
        '  }',
        '};',
        'void loadYogaImpl(__yogaArg);',
        'const Yoga = wrapAssembly(__yogaArg);',
        'export default Yoga;',
        "export * from './generated/YGEnums.js';"
      ].join('\n')
      return { contents, loader: 'js', resolveDir: resolve(args.path, '..') }
    })
  }
}

export async function buildTui(options) {
  const { source, out: destination } = productOutput(options.source, options.out, ['ui-tui', 'apps/shared', 'node_modules'])
  const esbuild = workspaceTool(source, 'ui-tui', 'esbuild')
  const { build } = await import(pathToFileURL(esbuild).href)
  const root = join(source, 'ui-tui')
  const inputs = buildInputs(source, 'tui')
  await withProduct(destination, async product => {
    const out = join(product, 'dist/entry.js')
    const { metafile } = await build({
      metafile: true,
      absWorkingDir: root,
      entryPoints: [resolve(root, 'src/entry.tsx')],
      bundle: true,
      platform: 'node',
      format: 'esm',
      target: 'node20',
      outfile: out,
      jsx: 'automatic',
      jsxImportSource: 'react',
      // Inline `@hgnull/ink` from source so the single-file TUI bundle resolves
      // synchronously with zero async `__esm` wrappers.
      alias: { '@hgnull/ink': resolve(root, 'packages/hgnull-ink/src/entry-exports.ts') },
      plugins: [stubDevtools, syncYogaLayout],
      // Some transitive deps use CommonJS `require(...)` at runtime. ESM bundles
      // don't get a `require` binding automatically, so we inject one.
      banner: {
        js: "import { createRequire as __cr } from 'node:module'; const require = __cr(import.meta.url);"
      },
      logLevel: 'info'
    })

    // esbuild preserves the shebang from src/entry.tsx into the bundle, but Nix's
    // patchShebangs phase mangles `/usr/bin/env -S node --foo --bar` (it strips
    // the `node` token, leaving a broken interpreter). The hermes_cli launcher
    // always invokes this file as `node dist/entry.js` anyway, so the shebang is
    // redundant — strip it.
    const body = readFileSync(out, 'utf8')
    if (body.startsWith('#!')) {
      writeFileSync(out, body.slice(body.indexOf('\n') + 1))
    }
    // Packaged Python code and the TUI can live in separate store paths.
    const helpers = join(product, 'dist/scripts')
    mkdirSync(helpers)
    for (const name of ['gateway_bootstrap.py', 'clipboard_image.py']) {
      cpSync(join(root, 'scripts', name), join(helpers, name))
    }
    const modules = Object.values(metafile.outputs).flatMap(output => Object.keys(output.inputs))
    writeNotices(source, join(product, 'dist'), root, [esbuild, ...modules])
    writeFileSync(join(product, 'package.json'), JSON.stringify({ type: 'module' }) + '\n')
    recordProduct({ source, product: 'tui', out: join(product, 'dist'), inputs })
  })
  return { out: destination, entry: join(destination, 'dist/entry.js') }
}

// The workspace's existing developer entrypoint retains ui-tui/dist without replacing
// the source workspace (a product includes its own package.json).
async function buildDeveloperTui() {
  const scratch = mkdtempSync(join(tmpdir(), 'hermes-tui-'))
  try {
    const result = await buildTui({ source: repoRoot, out: join(scratch, 'tui') })
    // TMPDIR and the source checkout need not share a filesystem.
    const staged = mkdtempSync(join(repoRoot, 'ui-tui/.dist-'))
    try {
      cpSync(join(result.out, 'dist'), staged, { recursive: true })
      publishDirectory(staged, join(repoRoot, 'ui-tui/dist'), { source: repoRoot })
    } finally {
      rmSync(staged, { recursive: true, force: true })
    }
    return { out: join(repoRoot, 'ui-tui'), entry: join(repoRoot, 'ui-tui/dist/entry.js') }
  } finally {
    rmSync(scratch, { recursive: true, force: true })
  }
}

if (isMain(import.meta.url)) {
  try {
    const result = process.argv.length === 2
      ? await buildDeveloperTui()
      : await buildTui(frontendArgs(process.argv.slice(2)))
    console.log(`built ${result.entry}`)
  } catch (error) {
    console.error(error)
    process.exitCode = 1
  }
}
