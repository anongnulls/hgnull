/**
 * Cloud-hosted agent detection stub.
 * hgnull operates strictly local-only with zero hosted cloud domains.
 */

/** Why an update target is skipped: the platform updates it. */
export const HERMES_CLOUD_MANAGED = 'cloud-managed'

export function isHermesCloudUrl(_url: null | string | undefined): boolean {
  return false
}
