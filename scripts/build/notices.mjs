// Bundle notices from the exact package installations selected by the compilers.
import { copyFileSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { rootNotices } from './frontend-common.mjs'

// These MIT tarballs omit LICENSE. Keep exceptions tied to reviewed versions.
// The two packages without copyright notices are identified by project.
const mitAttributions = new Map([
  ['@nous-research/ui@0.19.2', 'Project: Nous Research UI'],
  ['unicode-animations@1.0.3', 'Project: https://github.com/gunnargray-dev/unicode-animations'],
  ['@stitches/react@1.2.8', 'Copyright (c) 2020 Modulz\nCopyright © 2021-present Modulz.'],
  ['react-remove-scroll-bar@2.3.8', 'Copyright (c) 2025 Anton Korzunov <thekashey@gmail.com>'],
  ['yoga-layout@3.2.1', 'Copyright (c) Facebook, Inc. and its affiliates.\nCopyright (c) Meta Platforms, Inc. and affiliates.'],
])

function packageNotice(dir, source) {
  const { name, version, license } = JSON.parse(readFileSync(join(dir, 'package.json'), 'utf8'))
  const id = name + '@' + version
  const files = readdirSync(dir, { withFileTypes: true })
    .filter(entry => entry.isFile() && /^(?:licen[cs]e|copying|notice|copyrightnotice)(?:[.-]|$)/i.test(entry.name))
    .map(entry => entry.name).sort()
  const parts = [id]
  let hasLicense = false
  for (const file of files) {
    const body = readFileSync(join(dir, file), 'utf8')
    if (!body.trim()) throw new Error('Empty ' + file + ' in ' + id)
    parts.push(file + '\n' + body)
    if (/^(licen[cs]e|copying)/i.test(file)) hasLicense = true
  }
  if (!hasLicense) {
    if (license !== 'MIT' || !mitAttributions.has(id)) throw new Error('Missing license text for ' + id)
    const mit = readFileSync(join(source, 'LICENSE'), 'utf8')
    const start = mit.indexOf('Permission is hereby granted')
    if (start < 0) throw new Error('Cannot locate MIT permission text')
    parts.push('MIT License\n\n' + mitAttributions.get(id) + '\n\n' + mit.slice(start))
  }
  return parts.join('\n\n')
}

export function writeNotices(source, product, root, moduleIds) {
  const dirs = new Set()
  for (const id of moduleIds) {
    if (id.startsWith('\0')) continue
    // Take the innermost package, including scoped names and nested pnpm layouts.
    const file = resolve(root, id).replaceAll('\\', '/')
    const match = file.match(/^(.*\/node_modules\/(?:@[^/]+\/)?[^/]+)\//)
    if (match) dirs.add(match[1])
  }
  const texts = new Set(Array.from(dirs, dir => packageNotice(dir, source)))
  for (const file of rootNotices) copyFileSync(join(source, file), join(product, file))
  writeFileSync(join(product, 'JAVASCRIPT_LICENSES.txt'), [...texts].sort().join('\n\n-----\n\n') + '\n')
}
