import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { repoRoot } from './build/frontend-common.mjs'
import { writeNotices } from './build/notices.mjs'

const read = file => readFileSync(join(repoRoot, file), 'utf8')
const web = 'hermes_cli/web_dist'
const tui = 'ui-tui/dist'
const resources = 'dist/hgnull.app/Contents/Resources'
const notices = 'JAVASCRIPT_LICENSES.txt'

test('built notices match the installed web and terminal dependencies', () => {
  for (const [out, packages] of [
    [web, ['web/node_modules/react', 'web/node_modules/@xterm/xterm', 'web/node_modules/class-variance-authority']],
    [tui, ['ui-tui/node_modules/react', 'ui-tui/node_modules/undici', 'ui-tui/packages/hgnull-ink/node_modules/ink']],
  ]) {
    const text = read(join(out, notices))
    for (const dir of packages) {
      const { name, version } = JSON.parse(read(join(dir, 'package.json')))
      const section = text.split('\n-----\n').find(part => part.trimStart().startsWith(name + '@' + version + '\n'))
      assert.ok(section?.includes(read(join(dir, name === 'ink' ? 'license' : 'LICENSE'))), name)
    }
    assert.ok(text.includes('unicode-animations@'))
    for (const file of ['LICENSE', 'NOTICE', 'THIRD_PARTY_LICENSES.txt']) assert.equal(read(join(out, file)), read(file))
  }
  assert.match(read(join(tui, notices)), /yoga-layout@[^\n]+\n\nMIT License\n\nCopyright/)
  assert.ok(!read(join(tui, notices)).includes('@xterm/xterm@'))
})

test('dashboard fonts retain their notice and the app carries the dashboard notices', () => {
  const ofl = 'JetBrainsMono-OFL.txt'
  for (const name of [ofl, ...['Bold', 'Italic', 'Regular'].map(style => 'JetBrainsMono-' + style + '.woff2')]) {
    const file = join('fonts-terminal', name)
    assert.deepEqual(readFileSync(join(repoRoot, web, file)), readFileSync(join(repoRoot, 'web/public', file)))
  }
  if (process.platform === 'darwin') {
    assert.equal(read(join(resources, notices)), read(join(web, notices)))
    assert.equal(read(join(resources, ofl)), read(join(web, 'fonts-terminal', ofl)))
  }
})

test('preserve separate package versions and NOTICE files, reject missing licenses', t => {
  const out = mkdtempSync(join(tmpdir(), 'notice-test-'))
  t.after(() => rmSync(out, { recursive: true, force: true }))
  const ids = []
  for (const version of ['1.0.0', '2.0.0']) {
    const dir = join(out, 'node_modules', 'parent', version, 'node_modules/@scope/lib')
    mkdirSync(dir, { recursive: true })
    writeFileSync(join(dir, 'package.json'), JSON.stringify({ name: '@scope/lib', version, license: 'MIT' }))
    writeFileSync(join(dir, 'License.md'), 'terms ' + version)
    writeFileSync(join(dir, 'NOTICE'), 'attribution ' + version)
    ids.push(join(dir, 'index.js'), join(dir, 'second.js'))
  }
  writeNotices(repoRoot, out, out, ids)
  const text = readFileSync(join(out, notices), 'utf8')
  assert.equal(text.match(/@scope\/lib@/g).length, 2)
  for (const version of ['1.0.0', '2.0.0']) {
    assert.ok(text.includes('terms ' + version))
    assert.ok(text.includes('attribution ' + version))
  }
  rmSync(join(ids[0], '..', 'License.md'))
  assert.throws(() => writeNotices(repoRoot, out, out, ids), /Missing license text for @scope\/lib@1.0.0/)
})
