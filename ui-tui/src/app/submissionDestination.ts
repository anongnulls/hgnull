import { realpathSync } from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'

import { profileHome as getProfileHome } from '../lib/profileHome.js'

import { getUiState } from './uiStore.js'

export interface SubmissionDestination {
  readonly sid: string | null
  readonly storedSid?: string | null
  readonly profile: string
  readonly profileHome: string
  /** The owner's profile identity its receipts name (`target_profile_home`). */
  readonly ownerHome?: string
}

// Resolve existing ancestors too: a new profile may not have been created yet.
export function canonicalHome(path: string): string {
  try {
    return realpathSync(path)
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'ENOENT') {
      throw error
    }

    const parent = dirname(path)

    return parent === path ? path : join(canonicalHome(parent), basename(path))
  }
}

export function sameProfileHome(a?: string | null, b?: string | null): boolean {
  if (!a || !b) {
    return a === b
  }
  if (a === b) {
    return true
  }
  if (a.startsWith('/') || b.startsWith('/')) {
    return canonicalHome(resolve(a)) === canonicalHome(resolve(b))
  }
  return false
}

export function captureDestination(): SubmissionDestination {
  const { sid, info } = getUiState()
  const profileHome = canonicalHome(resolve(getProfileHome()))
  // An explicit HGNULL_TUI_GATEWAY_URL may serve another home or machine: its receipts name the
  // owner's profile_id (from the session snapshot), not this client's HGNULL_HOME (C22). The local
  // home still keys the offline journal and image cache.
  const owner = process.env.HGNULL_TUI_GATEWAY_URL?.trim() ? (info as { profile_id?: unknown } | null)?.profile_id : undefined

  return Object.freeze({
    sid,
    storedSid: info?.stored_session_id || null,
    profile: info?.profile_name || 'default',
    profileHome,
    ownerHome: typeof owner === 'string' && owner ? owner : profileHome
  })
}

export function isCurrentDestination(destination: SubmissionDestination): boolean {
  const current = captureDestination()

  return (
    current.sid === destination.sid &&
    current.profile === destination.profile &&
    current.profileHome === destination.profileHome
  )
}
