import type { GatewayClient } from '../gatewayClient.js'

/** Startup telemetry is permanently disabled in hgnull (zero unsolicited egress). */
export function reportStartupLatency(_gw: Pick<GatewayClient, 'request'>): void {
  // No-op in hgnull.
}
