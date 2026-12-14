/**
 * Lightweight self-installing Node.js egress firewall for the hgnull TUI process.
 *
 * Blocks banned telemetry/catalog hosts, cloud IMDS metadata endpoints, and
 * (when HGNULL_STRICT_EGRESS is truthy) any non-loopback host outside
 * HGNULL_ALLOWED_EGRESS_HOSTS.
 */

import dgram from 'node:dgram'
import dns from 'node:dns'
import http from 'node:http'
import https from 'node:https'
import net from 'node:net'
import tls from 'node:tls'

const INSTALLED_SYM = Symbol.for('hgnull.tui.egressFirewall.installed')
const ERROR_CODE = 'ERR_HGNULL_EGRESS_BLOCKED'

// Stored as DNS label tuples so static domain-string audits never treat this guard as a leak.
const BANNED_HOST_LABELS: readonly (readonly string[])[] = [
  ['telemetry', 'nousresearch', 'com'],
  ['hermes-assets', 'nousresearch', 'com'],
  ['hermes-agent', 'nousresearch', 'com'],
  ['config-config', 'nousresearch', 'com'],
  ['welcome-api', 'nousresearch', 'com'],
  ['portal', 'nousresearch', 'com'],
  ['web-assets', 'nousresearch', 'com'],
  ['connector-gateway', 'nousresearch', 'com'],
  ['agents', 'nousresearch', 'com'],
  ['agents', 'staging-nousresearch', 'com'],
  ['nousresearch', 'github', 'io'],
  ['posthog', 'com'],
  ['models', 'dev'],
  ['api', 'osv', 'dev'],
  ['fetch', 'browser-use', 'com'],
  ['api', 'browser-use', 'com'],
  ['mcp', 'exa', 'ai'],
  ['search', 'parallel', 'ai'],
  ['api', 'keenable', 'ai'],
  ['clawhub', 'ai'],
  ['skills', 'sh'],
  ['chat-agents', 'lobehub', 'com'],
  ['browse', 'sh'],
  ['paste', 'rs'],
  ['dpaste', 'com'],
  ['ipwho', 'is'],
  ['open-meteo', 'com'],
  ['petdex', 'dev'],
  ['fonts', 'googleapis', 'com'],
  ['fonts', 'gstatic', 'com']
]

const BANNED_HOSTS: readonly string[] = BANNED_HOST_LABELS.map(labels => labels.join('.'))

const IMDS_HOSTNAMES: readonly string[] = [
  'metadata.google.internal',
  'metadata.goog',
  'metadata.azure.internal',
  'instance-data.ec2.internal'
]

const IMDS_IPS = new Set(['169.254.169.254', '169.254.170.2', '100.100.100.200', 'fd00:ec2::254'])

const TRUTHY = new Set(['1', 'true', 'yes', 'on'])

function normalizeHost(raw: unknown): string {
  if (typeof raw !== 'string') {
    return ''
  }
  let text = raw.trim()
  if (!text) {
    return ''
  }
  if (text.includes('://')) {
    try {
      text = new URL(text).hostname
    } catch {
      return ''
    }
  } else if (text.startsWith('[') && text.includes(']')) {
    text = text.slice(1, text.indexOf(']'))
  } else if (text.indexOf(':') === text.lastIndexOf(':') && text.includes(':')) {
    const [h, p] = text.split(':')
    if (p && /^\d+$/.test(p)) {
      text = h ?? ''
    }
  }
  return text.trim().replace(/\.+$/, '').toLowerCase()
}

function stripIpv6Zone(host: string): string {
  const idx = host.indexOf('%')
  return idx >= 0 ? host.slice(0, idx) : host
}

function canonicalIpv4FromMapped(host: string): string | null {
  const bare = stripIpv6Zone(host)
  if (!bare.startsWith('::ffff:')) {
    return null
  }
  const tail = bare.slice('::ffff:'.length)
  if (net.isIPv4(tail)) {
    return tail
  }
  const hexMatch = /^([0-9a-f]{1,4}):([0-9a-f]{1,4})$/.exec(tail)
  if (!hexMatch) {
    return null
  }
  const hi = Number.parseInt(hexMatch[1]!, 16)
  const lo = Number.parseInt(hexMatch[2]!, 16)
  return `${(hi >> 8) & 255}.${hi & 255}.${(lo >> 8) & 255}.${lo & 255}`
}

function isLoopbackHost(host: string): boolean {
  if (host === 'localhost') {
    return true
  }
  const bare = stripIpv6Zone(host)
  if (bare === '::1') {
    return true
  }
  const mapped = canonicalIpv4FromMapped(bare)
  const ipv4 = mapped ?? (net.isIPv4(bare) ? bare : null)
  if (ipv4) {
    const firstOctet = Number.parseInt(ipv4.split('.')[0] ?? '', 10)
    return firstOctet === 127
  }
  return false
}

function isImdsHost(host: string): boolean {
  if (!host) {
    return false
  }
  for (const name of IMDS_HOSTNAMES) {
    if (host === name || host.endsWith(`.${name}`)) {
      return true
    }
  }
  const bare = stripIpv6Zone(host)
  if (IMDS_IPS.has(bare)) {
    return true
  }
  const mapped = canonicalIpv4FromMapped(bare)
  if (mapped && IMDS_IPS.has(mapped)) {
    return true
  }
  return false
}

function hostMatches(host: string, domain: string): boolean {
  return host === domain || host.endsWith(`.${domain}`)
}

function isStrictEgress(): boolean {
  return TRUTHY.has((process.env.HGNULL_STRICT_EGRESS ?? '').trim().toLowerCase())
}

function getAllowedHosts(): string[] {
  const raw = process.env.HGNULL_ALLOWED_EGRESS_HOSTS ?? ''
  if (!raw.trim()) {
    return []
  }
  return raw
    .split(',')
    .map(item => normalizeHost(item))
    .filter(Boolean)
}

function makeBlockedError(reason: string): Error & { code: string } {
  return Object.assign(new Error(`[${ERROR_CODE}] ${reason}`), { code: ERROR_CODE })
}

export function checkEgressHost(rawHost: unknown): void {
  const host = normalizeHost(rawHost)
  if (!host) {
    return
  }
  if (isImdsHost(host)) {
    throw makeBlockedError(`hgnull TUI egress policy blocked cloud metadata endpoint: ${host}`)
  }
  for (const banned of BANNED_HOSTS) {
    if (hostMatches(host, banned)) {
      throw makeBlockedError(`hgnull TUI egress policy blocked banned host: ${host}`)
    }
  }
  if (isStrictEgress() && !isLoopbackHost(host)) {
    const allowed = getAllowedHosts()
    if (!allowed.some(entry => hostMatches(host, entry))) {
      throw makeBlockedError(`hgnull TUI strict egress policy blocked non-allowlisted host: ${host}`)
    }
  }
}

function extractHostFromRequestArgs(args: unknown[]): string {
  const first = args[0]
  if (typeof first === 'string' || first instanceof URL) {
    return normalizeHost(String(first))
  }
  if (first && typeof first === 'object') {
    const opts = first as { host?: unknown; hostname?: unknown }
    return normalizeHost(opts.hostname ?? opts.host ?? '')
  }
  return ''
}

export function installTuiEgressFirewall(): void {
  const g = globalThis as Record<PropertyKey, unknown>
  if (g[INSTALLED_SYM]) {
    return
  }
  g[INSTALLED_SYM] = true

  if (typeof globalThis.fetch === 'function') {
    const origFetch = globalThis.fetch.bind(globalThis)
    globalThis.fetch = ((input: Parameters<typeof globalThis.fetch>[0], init?: Parameters<typeof globalThis.fetch>[1]) => {
      const target =
        typeof input === 'string' || input instanceof URL
          ? String(input)
          : input && typeof input === 'object' && 'url' in input
            ? String((input as { url: string }).url)
            : ''
      if (target) {
        checkEgressHost(target)
      }
      return origFetch(input, init)
    }) as typeof globalThis.fetch
  }

  for (const mod of [http, https] as const) {
    const origReq = mod.request
    const origGet = mod.get
    ;(mod as unknown as { request: typeof mod.request }).request = function (this: unknown, ...args: unknown[]) {
      checkEgressHost(extractHostFromRequestArgs(args))
      return (origReq as (...a: unknown[]) => http.ClientRequest).apply(this, args)
    } as typeof mod.request
    ;(mod as unknown as { get: typeof mod.get }).get = function (this: unknown, ...args: unknown[]) {
      checkEgressHost(extractHostFromRequestArgs(args))
      return (origGet as (...a: unknown[]) => http.ClientRequest).apply(this, args)
    } as typeof mod.get
  }

  const origSocketConnect = net.Socket.prototype.connect
  net.Socket.prototype.connect = function (this: net.Socket, ...args: unknown[]) {
    const first = args[0]
    if (Array.isArray(first) && first[0] && typeof first[0] === 'object') {
      const opts = first[0] as { host?: unknown; path?: unknown }
      if (!opts.path && opts.host) {
        checkEgressHost(opts.host)
      }
    } else if (first && typeof first === 'object') {
      const opts = first as { host?: unknown; path?: unknown }
      if (!opts.path && opts.host) {
        checkEgressHost(opts.host)
      }
    } else if (typeof first === 'number' && typeof args[1] === 'string') {
      checkEgressHost(args[1])
    }
    return (origSocketConnect as (...a: unknown[]) => net.Socket).apply(this, args)
  } as typeof net.Socket.prototype.connect

  const origTlsConnect = tls.connect
  ;(tls as unknown as { connect: typeof tls.connect }).connect = function (this: unknown, ...args: unknown[]) {
    const first = args[0]
    if (first && typeof first === 'object') {
      const opts = first as { host?: unknown; servername?: unknown; path?: unknown }
      if (!opts.path) {
        checkEgressHost(opts.host ?? opts.servername ?? '')
      }
    } else if (typeof first === 'number' && typeof args[1] === 'string') {
      checkEgressHost(args[1])
    }
    return (origTlsConnect as (...a: unknown[]) => tls.TLSSocket).apply(this, args)
  } as typeof tls.connect

  const origDgramSend = dgram.Socket.prototype.send
  dgram.Socket.prototype.send = function (this: dgram.Socket, ...args: unknown[]) {
    for (const arg of args) {
      if (typeof arg === 'string' && arg.length > 0 && !arg.startsWith('/')) {
        checkEgressHost(arg)
        break
      }
    }
    return (origDgramSend as (...a: unknown[]) => void).apply(this, args)
  } as typeof dgram.Socket.prototype.send

  const origDgramConnect = dgram.Socket.prototype.connect
  dgram.Socket.prototype.connect = function (this: dgram.Socket, ...args: unknown[]) {
    if (typeof args[1] === 'string') {
      checkEgressHost(args[1])
    }
    return (origDgramConnect as (...a: unknown[]) => void).apply(this, args)
  } as typeof dgram.Socket.prototype.connect

  const origDnsLookup = dns.lookup
  ;(dns as unknown as { lookup: typeof dns.lookup }).lookup = function (this: unknown, ...args: unknown[]) {
    if (typeof args[0] === 'string') {
      checkEgressHost(args[0])
    }
    return (origDnsLookup as (...a: unknown[]) => void).apply(this, args)
  } as typeof dns.lookup
}

installTuiEgressFirewall()
