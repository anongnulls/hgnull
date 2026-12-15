// Optional local browser check. Supply existing tools, never download a browser.
import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { once } from 'node:events'
import { constants, closeSync, readSync, mkdirSync, mkdtempSync, openSync, rmSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'

const { chromium } = createRequire(import.meta.url)(process.env.HGNULL_PLAYWRIGHT_CORE || 'playwright-core')
const root = mkdtempSync(join(tmpdir(), 'dashboard-'))
const env = { PATH: process.env.PATH, HOME: root, TMPDIR: root, LANG: 'en_US.UTF-8' }
let server, browser, fd
let stage = 'starting'
try {
  // Test-only profile. The browser rejects every non-dashboard destination.
  const profile = join(root, 'profile')
  mkdirSync(profile)
  writeFileSync(join(profile, '.env'), 'PERPLEXITY_API_KEY=fixture\nTAVILY_API_KEY=fixture\n')
  // The one-use launch URL stays on a private readiness pipe.
  const fifo = join(root, 'ready')
  execFileSync('mkfifo', [fifo])
  fd = openSync(fifo, constants.O_RDWR | constants.O_NONBLOCK)
  server = spawn('/bin/sh', ['-c',
    'exec .venv/bin/python -I -m hermes_cli.main dashboard --no-open --isolated --port 0 --skip-build --ready-fd 3 3>"$1"',
    '--', fifo], {
    env: { ...env, HGNULL_HOME: profile, HGNULL_DESKTOP_APP: '1',
      HGNULL_STRICT_EGRESS: '1', HGNULL_PARENT_PID: String(process.pid) },
    stdio: 'ignore',
  })
  const line = Buffer.alloc(8192)
  let size = 0
  for (let tries = 0; tries < 200 && server.exitCode === null; tries++) {
    try {
      size += readSync(fd, line, size, line.length - size, null)
      if (line.includes(10)) break
    } catch (error) {
      if (error.code !== 'EAGAIN') throw error
    }
    await delay(100)
  }
  const { url, port } = JSON.parse(line.subarray(0, size).toString())
  const origin = 'http://127.0.0.1:' + port
  assert.equal(new URL(url).origin, origin)
  browser = await chromium.launch({ executablePath: process.env.HGNULL_CHROMIUM, env })
  const page = await browser.newPage({ colorScheme: 'dark', serviceWorkers: 'block' })
  page.setDefaultTimeout(7500)
  let errors = 0
  await page.route('**/*', route => {
    if (new URL(route.request().url()).origin === origin) return route.continue()
    errors++
    return route.abort()
  })
  page.on('pageerror', () => errors++)
  page.on('response', r => { if (r.status() >= 400) errors++ })
  await page.goto(url)
  const menu = page.getByRole('button', { name: 'Switch theme', exact: true })
  await menu.waitFor()
  const checkPalette = async scheme => {
    await menu.waitFor()
    await page.waitForFunction(expected => {
      if ((document.documentElement.dataset.monochrome || '') !== expected) return false
      return ['text-warning', 'text-success', 'text-destructive'].every(color => {
        const probe = document.createElement('span')
        probe.className = color
        document.body.append(probe)
        const rgb = getComputedStyle(probe).color.match(/[0-9]+/g)
        probe.remove()
        return (new Set(rgb).size === 1) === Boolean(expected)
      })
    }, scheme)
  }
  for (const colorScheme of ['dark', 'light']) {
    await page.emulateMedia({ colorScheme })
    for (const path of ['models', 'config', 'system', 'env', 'sessions', 'skills', 'plugins',
      'mcp', 'profiles', 'channels', 'cron', 'logs', 'files']) {
      stage = colorScheme + ' ' + path
      await page.goto(origin + '/' + path)
      await checkPalette(colorScheme)
      await page.locator('main').first().waitFor()
      await page.waitForTimeout(500)
      if (path === 'logs') {
        const content = page.locator('main').first()
        await page.locator('#logs-raw').waitFor()
        assert.doesNotMatch(await content.innerText(), /\bhermes_cli\.|nous\/welcome/)
        await page.locator('#logs-raw').click()
        await page.getByText(/hermes_cli\./).first().waitFor()
        await page.locator('#logs-raw').click()
      }
      assert.equal(errors, 0)
    }
  }
  for (const name of ['Midnight', 'Cyberpunk', 'System']) {
    stage = name
    await menu.click()
    await page.getByRole('option').filter({ has: page.getByText(name, { exact: true }) }).first().click()
    await checkPalette(name === 'System' ? 'light' : '')
    await page.reload()
    await checkPalette(name === 'System' ? 'light' : '')
    assert.equal(errors, 0)
  }
  for (const [web, expected] of [
    [{ use_gateway: true, search_backend: 'perplexity' }, ['Perplexity']],
    [{ search_backend: 'perplexity', extract_backend: 'tavily' }, ['Perplexity', 'Tavily']],
    [{ backend: 'perplexity', provider_tier: { perplexity: 'free' } }, []],
    [{ backend: 'nous' }, []],
  ]) {
    stage = 'web provider selection'
    writeFileSync(join(profile, 'config.yaml'), JSON.stringify({ web }))
    await page.goto(origin + '/skills')
    await page.getByRole('button', { name: /Toolsets/i }).first().click()
    const configure = page.getByRole('button', { name: 'Configure', exact: true })
    const webCard = page.locator('div').filter({ has: page.getByText('web_search', { exact: true }) })
      .filter({ has: configure }).last()
    await webCard.getByRole('button', { name: 'Configure', exact: true }).click()
    const active = []
    for (const name of ['Perplexity', 'Tavily']) {
      const row = page.getByText(name, { exact: true }).locator('../..')
      if ((await row.innerText()).includes('Selected')) active.push(name)
    }
    assert.deepEqual(active, expected)
    assert.equal(errors, 0)
  }
  console.log('Dashboard routes, persisted palettes and provider selections passed.')
} catch {
  // Browser errors may include a URL containing the one-use launch ticket.
  console.error('Dashboard smoke check failed while checking ' + stage)
  process.exitCode = 1
} finally {
  await browser?.close()
  server?.kill()
  if (server && server.exitCode === null && !server.signalCode) await once(server, 'exit')
  if (fd !== undefined) closeSync(fd)
  rmSync(root, { recursive: true, force: true })
}
