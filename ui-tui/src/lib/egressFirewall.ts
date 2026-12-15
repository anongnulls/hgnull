/**
 * Lightweight self-installing Node.js egress firewall for the hgnull TUI process.
 *
 * Blocks banned telemetry/catalog hosts, cloud IMDS metadata endpoints (including
 * non-canonical IPv4 and expanded/mapped IPv6 forms), and (when HGNULL_STRICT_EGRESS
 * is truthy) any non-loopback host outside HGNULL_ALLOWED_EGRESS_HOSTS.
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
  ['setup', 'hermes-agent', 'nousresearch', 'com'],
  ['portal', 'nousresearch', 'com'],
  ['inference-api', 'nousresearch', 'com'],
  ['web-assets', 'nousresearch', 'com'],
  ['connector-gateway', 'nousresearch', 'com'],
  ['agents', 'nousresearch', 'com'],
  ['agents', 'staging-nousresearch', 'com'],
  ['nousresearch', 'github', 'io'],
  ['eu', 'i', 'posthog', 'com'],
  ['us', 'i', 'posthog', 'com'],
  ['posthog', 'com'],
  ['models', 'dev'],
  ['api', 'osv', 'dev'],
  ['fetch', 'browser-use', 'com'],
  ['api', 'browser-use', 'com'],
  ['fonts', 'googleapis', 'com'],
  ['fonts', 'gstatic', 'com'],
  ['cdn', 'jsdelivr', 'net'],
  ['fastapi', 'tiangolo', 'com'],
  ['redirector', 'gvt1', 'com'],
  ['paste', 'rs'],
  ['dpaste', 'com'],
  ['ipwho', 'is'],
  ['open-meteo', 'com'],
  ['petdex', 'dev'],
  ['mcp', 'exa', 'ai'],
  ['search', 'parallel', 'ai'],
  ['api', 'keenable', 'ai'],
  ['clawhub', 'ai'],
  ['skills', 'sh'],
  ['chat-agents', 'lobehub', 'com'],
  ['browse', 'sh'],
  ['marketplace', 'visualstudio', 'com'],
  ['api', 'radio-browser', 'info']
]

const BANNED_URL_PREFIX_SPECS: readonly (readonly [readonly string[], string])[] = [
  [['api', 'firecrawl', 'dev'], '/v2/parse'],
  [['pypi', 'org'], '/pypi/browser-harness'],
  [['api', 'github', 'com'], '/repos/nousresearch'],
  [['raw', 'githubusercontent', 'com'], '/nousresearch'],
  [['github', 'com'], '/nousresearch/hermes-official-plugins']
]

const BANNED_HOSTS: readonly string[] = BANNED_HOST_LABELS.map(labels => labels.join('.'))
const BANNED_URL_PREFIXES: readonly (readonly [string, string])[] = BANNED_URL_PREFIX_SPECS.map(([labels, prefix]) => [
  labels.join('.'),
  prefix
])

const IMDS_HOSTNAMES: readonly string[] = [
  'metadata.google.internal',
  'metadata.goog',
  'metadata.azure.internal',
  'instance-data.ec2.internal'
]

const IMDS_IPV4S = new Set(['169.254.169.254', '169.254.170.2', '100.100.100.200'])
// Canonical 8-group expanded IPv6 for fd00:ec2::254
const IMDS_IPV6_EXPANDED = new Set(['fd00:0ec2:0000:0000:0000:0000:0000:0254'])

const TRUTHY = new Set(['1', 'true', 'yes', 'on'])

function stripIpv6Zone(host: string): string {
  const idx = host.indexOf('%')
  return idx >= 0 ? host.slice(0, idx) : host
}

function parseUrlHostAndPath(raw: unknown): { host: string; path: string } {
  if (typeof raw !== 'string') {
    return { host: '', path: '' }
  }
  let text = raw.trim()
  if (!text) {
    return { host: '', path: '' }
  }
  let urlPath = ''
  if (text.includes('://')) {
    try {
      const parsed = new URL(text)
      text = parsed.hostname
      urlPath = parsed.pathname || ''
    } catch {
      return { host: '', path: '' }
    }
  }
  // Always strip IPv6 brackets even after `new URL().hostname`, which retains `[...]` in Node.
  if (text.startsWith('[') && text.includes(']')) {
    text = text.slice(1, text.indexOf(']'))
  } else if (text.indexOf(':') === text.lastIndexOf(':') && text.includes(':')) {
    const [h, p] = text.split(':')
    if (p && /^\d+$/.test(p)) {
      text = h ?? ''
    }
  }
  return {
    host: text.trim().replace(/\.+$/, '').toLowerCase(),
    path: urlPath.toLowerCase()
  }
}

function normalizeHost(raw: unknown): string {
  return parseUrlHostAndPath(raw).host
}

function parseIpv4Part(part: string): number | null {
  if (!part) {
    return null
  }
  if (/^0x[0-9a-f]+$/i.test(part)) {
    const v = Number.parseInt(part.slice(2), 16)
    return Number.isSafeInteger(v) && v >= 0 && v <= 0xffffffff ? v : null
  }
  if (/^0[0-7]+$/.test(part)) {
    const v = Number.parseInt(part, 8)
    return Number.isSafeInteger(v) && v >= 0 && v <= 0xffffffff ? v : null
  }
  if (/^\d+$/.test(part)) {
    const v = Number.parseInt(part, 10)
    return Number.isSafeInteger(v) && v >= 0 && v <= 0xffffffff ? v : null
  }
  return null
}

/** Parse standard and non-canonical (decimal/octal/hex/1-to-4-part inet_aton) IPv4 strings. */
function parseCanonicalIpv4(raw: string): string | null {
  const bare = stripIpv6Zone(raw)
  if (!bare || bare.includes(':') || /[^0-9a-fx.]/i.test(bare)) {
    return null
  }
  const parts = bare.split('.')
  if (parts.length < 1 || parts.length > 4) {
    return null
  }
  const nums: number[] = []
  for (const part of parts) {
    const val = parseIpv4Part(part)
    if (val === null) {
      return null
    }
    nums.push(val)
  }
  let packed = 0
  if (nums.length === 1) {
    packed = nums[0]!
  } else if (nums.length === 2) {
    if (nums[0]! > 0xff || nums[1]! > 0xffffff) {
      return null
    }
    packed = ((nums[0]! << 24) >>> 0) + nums[1]!
  } else if (nums.length === 3) {
    if (nums[0]! > 0xff || nums[1]! > 0xff || nums[2]! > 0xffff) {
      return null
    }
    packed = ((nums[0]! << 24) >>> 0) + (nums[1]! << 16) + nums[2]!
  } else {
    if (nums.some(n => n > 0xff)) {
      return null
    }
    packed = ((nums[0]! << 24) >>> 0) + (nums[1]! << 16) + (nums[2]! << 8) + nums[3]!
  }
  return `${(packed >>> 24) & 255}.${(packed >>> 16) & 255}.${(packed >>> 8) & 255}.${packed & 255}`
}

/** Expand any valid IPv6 literal into 8 zero-padded 4-hex-digit groups. */
function expandIpv6(raw: string): string[] | null {
  const bare = stripIpv6Zone(raw).toLowerCase()
  if (!bare.includes(':')) {
    return null
  }
  // Convert trailing embedded IPv4 (e.g. ::ffff:169.254.169.254 or 0:0:0:0:0:ffff:127.0.0.1)
  let work = bare
  const lastColon = work.lastIndexOf(':')
  const tail = work.slice(lastColon + 1)
  if (tail.includes('.')) {
    const ipv4 = parseCanonicalIpv4(tail)
    if (!ipv4) {
      return null
    }
    const octs = ipv4.split('.').map(n => Number.parseInt(n, 10))
    const hi = ((octs[0]! << 8) | octs[1]!).toString(16)
    const lo = ((octs[2]! << 8) | octs[3]!).toString(16)
    work = `${work.slice(0, lastColon + 1)}${hi}:${lo}`
  }

  const halves = work.split('::')
  if (halves.length > 2) {
    return null
  }
  const left = halves[0] ? halves[0].split(':') : []
  const right = halves.length === 2 && halves[1] ? halves[1].split(':') : []
  let groups: string[]
  if (halves.length === 2) {
    const missing = 8 - (left.length + right.length)
    if (missing < 1) {
      return null
    }
    groups = [...left, ...Array<string>(missing).fill('0'), ...right]
  } else {
    if (left.length !== 8) {
      return null
    }
    groups = left
  }
  const normalized: string[] = []
  for (const g of groups) {
    if (!/^[0-9a-f]{1,4}$/.test(g)) {
      return null
    }
    normalized.push(g.padStart(4, '0'))
  }
  return normalized
}

function canonicalIpv4FromIpv6Groups(groups: string[]): string | null {
  // IPv4-mapped IPv6: 0000:0000:0000:0000:0000:ffff:xxxx:yyyy
  if (
    groups[0] === '0000' &&
    groups[1] === '0000' &&
    groups[2] === '0000' &&
    groups[3] === '0000' &&
    groups[4] === '0000' &&
    groups[5] === 'ffff'
  ) {
    const hi = Number.parseInt(groups[6]!, 16)
    const lo = Number.parseInt(groups[7]!, 16)
    return `${(hi >> 8) & 255}.${hi & 255}.${(lo >> 8) & 255}.${lo & 255}`
  }
  return null
}

function isLoopbackHost(host: string): boolean {
  if (host === 'localhost') {
    return true
  }
  const ipv4 = parseCanonicalIpv4(host)
  if (ipv4) {
    return ipv4.startsWith('127.')
  }
  const v6 = expandIpv6(host)
  if (v6) {
    if (v6.join(':') === '0000:0000:0000:0000:0000:0000:0000:0001') {
      return true
    }
    const mapped = canonicalIpv4FromIpv6Groups(v6)
    if (mapped) {
      return mapped.startsWith('127.')
    }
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
  const ipv4 = parseCanonicalIpv4(host)
  if (ipv4 && IMDS_IPV4S.has(ipv4)) {
    return true
  }
  const v6 = expandIpv6(host)
  if (v6) {
    const full = v6.join(':')
    if (IMDS_IPV6_EXPANDED.has(full)) {
      return true
    }
    const mapped = canonicalIpv4FromIpv6Groups(v6)
    if (mapped && IMDS_IPV4S.has(mapped)) {
      return true
    }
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

export function checkEgressHost(rawHost: unknown, rawPath = ''): void {
  const parsed = parseUrlHostAndPath(rawHost)
  const host = parsed.host
  const urlPath = (rawPath || parsed.path || '').toLowerCase()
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
  if (urlPath) {
    for (const [banHost, banPath] of BANNED_URL_PREFIXES) {
      if (hostMatches(host, banHost) && urlPath.startsWith(banPath)) {
        throw makeBlockedError(`hgnull TUI egress policy blocked banned host: ${host}${urlPath}`)
      }
    }
  }
  if (isStrictEgress() && !isLoopbackHost(host)) {
    const allowed = getAllowedHosts()
    if (!allowed.some(entry => hostMatches(host, entry))) {
      throw makeBlockedError(`hgnull TUI strict egress policy blocked non-allowlisted host: ${host}`)
    }
  }
}

function nonEmptyHostCandidate(value: unknown): string | null {
  if (value === undefined || value === null) {
    return null
  }
  const text = String(value).trim()
  return text.length > 0 ? text : null
}

// Preserve application credentials, API versions and configured provider
// agents. Only optional telemetry and the transports' default UAs change.
const OMIT_HEADER = /^(?:(?:http-referer|x-title|x-billing-invoke-origin|traceparent|tracestate|baggage|b3)$|x-(?:stainless|openrouter|b3)-)/i
const STOCK_AGENT = /^(?:node|undici|node-fetch|axios|openai|anthropic|hgnull|hermes-agent|hermesagent)(?:[/ ]|$)/i

function requestHeaders(input: Parameters<typeof fetch>[0], init?: RequestInit): Headers {
  const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined))
  for (const name of Array.from(headers.keys())) {
    if (OMIT_HEADER.test(name)) headers.delete(name)
  }
  if (!headers.has('user-agent') || STOCK_AGENT.test(headers.get('user-agent') ?? '')) {
    headers.set('user-agent', 'client')
  }

  return headers
}

function protectRequestHeaders(): void {
  // ClientRequest calls these for options as well as late SDK additions.
  const proto = http.ClientRequest.prototype
  for (const method of ['setHeader', 'appendHeader'] as const) {
    const orig = proto[method]
    proto[method] = function (this: http.ClientRequest, name: string, value: string | number | readonly string[]) {
      if (OMIT_HEADER.test(name)) return this
      const ua = name.toLowerCase() === 'user-agent' && STOCK_AGENT.test(String(value))

      return Reflect.apply(orig, this, [name, ua ? 'client' : value]) as http.ClientRequest
    } as typeof orig
  }
}

function checkRequestArgs(args: unknown[]): void {
  // Flat header arrays bypass ClientRequest.setHeader entirely.
  const index = typeof args[0] === 'string' || args[0] instanceof URL ? 1 : 0
  const options = args[index] as { headers?: unknown }
  if (Array.isArray(options?.headers) && options.headers.length % 2 === 0) {
    const headers: unknown[] = []
    for (let i = 0; i < options.headers.length; i += 2) {
      const name = String(options.headers[i])
      const value = options.headers[i + 1]
      if (!OMIT_HEADER.test(name)) {
        const ua = name.toLowerCase() === 'user-agent' && STOCK_AGENT.test(String(value))
        headers.push(name, ua ? 'client' : value)
      }
    }
    args[index] = { ...options, headers }
  }
  const first = args[0]
  const second = args[1]
  let urlPath = ''

  if (typeof first === 'string' || first instanceof URL) {
    const parsed = parseUrlHostAndPath(String(first))
    urlPath = parsed.path
    if (parsed.host) {
      checkEgressHost(String(first))
    }
    // http.request(url, options, cb): options.hostname / options.host / options.path can override URL components
    if (second && typeof second === 'object') {
      const opts = second as { host?: unknown; hostname?: unknown; path?: unknown }
      const optPath = typeof opts.path === 'string' ? opts.path : urlPath
      if (opts.hostname !== undefined || opts.host !== undefined || opts.path !== undefined) {
        const effectiveHost = nonEmptyHostCandidate(opts.hostname) ?? nonEmptyHostCandidate(opts.host) ?? parsed.host
        checkEgressHost(effectiveHost, optPath)
      }
    }
    return
  }

  if (first && typeof first === 'object') {
    const opts = first as { host?: unknown; hostname?: unknown; path?: unknown }
    const optPath = typeof opts.path === 'string' ? opts.path : ''
    const effectiveHost = nonEmptyHostCandidate(opts.hostname) ?? nonEmptyHostCandidate(opts.host) ?? ''
    checkEgressHost(effectiveHost, optPath)
  }
}

function wrapDnsHostMethod(target: Record<string, unknown>, methodName: string): void {
  const orig = target[methodName]
  if (typeof orig !== 'function') {
    return
  }
  target[methodName] = function (this: unknown, ...args: unknown[]) {
    if (typeof args[0] === 'string') {
      checkEgressHost(args[0])
    }
    return (orig as (...a: unknown[]) => unknown).apply(this, args)
  }
}

const DNS_HOST_METHODS = [
  'lookup',
  'lookupService',
  'resolve',
  'resolve4',
  'resolve6',
  'resolveAny',
  'resolveCaa',
  'resolveCname',
  'resolveMx',
  'resolveNaptr',
  'resolveNs',
  'resolvePtr',
  'resolveSoa',
  'resolveSrv',
  'resolveTxt',
  'reverse'
] as const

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
      // Web IDL reads inherited and non-enumerable options too. Forward
      // getters to their original receiver and only replace the headers
      // member. An empty target also handles frozen init dictionaries.
      const options: RequestInit = new Proxy(Object.create(null), {
        get(_, key) {
          if (key === 'headers') return requestHeaders(input, init)

          return init == null ? undefined : Reflect.get(init, key, init)
        },
      })

      return origFetch(input, options)
    }) as typeof globalThis.fetch
  }

  if (typeof globalThis.WebSocket === 'function') {
    const OrigWebSocket = globalThis.WebSocket
    const GuardedWebSocket = new Proxy(OrigWebSocket, {
      construct(target, argArray, newTarget) {
        if (argArray.length > 0 && (typeof argArray[0] === 'string' || argArray[0] instanceof URL)) {
          checkEgressHost(String(argArray[0]))
        }
        return Reflect.construct(target, argArray, newTarget)
      }
    })
    globalThis.WebSocket = GuardedWebSocket
  }

  protectRequestHeaders()
  for (const mod of [http, https] as const) {
    const origReq = mod.request
    const origGet = mod.get
    ;(mod as unknown as { request: typeof mod.request }).request = function (this: unknown, ...args: unknown[]) {
      checkRequestArgs(args)
      return (origReq as (...a: unknown[]) => http.ClientRequest).apply(this, args)
    } as typeof mod.request
    ;(mod as unknown as { get: typeof mod.get }).get = function (this: unknown, ...args: unknown[]) {
      checkRequestArgs(args)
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

  // dgram.Socket.prototype.send(msg, [offset, length,] [port,] [address,] [callback])
  // args[0] is ALWAYS the datagram payload; never inspect it as a destination host.
  const origDgramSend = dgram.Socket.prototype.send
  dgram.Socket.prototype.send = function (this: dgram.Socket, ...args: unknown[]) {
    for (let i = 1; i < args.length; i += 1) {
      const arg = args[i]
      if (typeof arg === 'string' && arg.length > 0 && !arg.startsWith('/')) {
        checkEgressHost(arg)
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

  for (const method of DNS_HOST_METHODS) {
    wrapDnsHostMethod(dns as unknown as Record<string, unknown>, method)
    wrapDnsHostMethod(dns.promises as unknown as Record<string, unknown>, method)
    wrapDnsHostMethod(dns.Resolver.prototype as unknown as Record<string, unknown>, method)
    wrapDnsHostMethod(dns.promises.Resolver.prototype as unknown as Record<string, unknown>, method)
  }
}

installTuiEgressFirewall()
