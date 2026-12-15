import { readFileSync } from 'node:fs'
import { posix } from 'node:path'
import { load } from 'js-yaml'
import { expect, it } from 'vitest'

import { evaluate } from './cache-policy.mjs'

const action = path => load(readFileSync(new URL(path, import.meta.url), 'utf8'))

// Key isolation, offline wheel/receipt relocation and the transport action are
// covered by tests/scripts/test_desktop_build_cache.py. These declarations guard
// the caller seam: a cache hit never replaces preparation.
const desktop = action('../.github/workflows/desktop-bundled-release.yml')
const desktopLinux = action('../.github/workflows/desktop-release-linux.yml')
const payload = action('../.github/workflows/pm-bundle.yml')
const BUILD_CACHE = './.github/actions/desktop-build-cache'
// Jobs are found by the cache action they use, not by id: build legs get
// split and renamed while this contract stays the same.
const cacheUsers = workflow => Object.entries(workflow.jobs)
  .filter(([, job]) => (job.steps ?? []).some(step => step.uses === BUILD_CACHE))
const targetOf = job => job.strategy.matrix.target.map(row => row.label)
const desktopLegs = [...cacheUsers(desktop), ...cacheUsers(desktopLinux)]

const SHA = 'a'.repeat(40)
// A release leg builds only for Stable Release's candidate phase (stable-release.yml passes
// release-phase: candidate and no upload_release); a direct tag dispatch is refused at validate.
const dispatches = {
  candidate: { build_commit: '', channel: '', 'release-phase': 'candidate', upload_release: false },
  commit: { build_commit: SHA, channel: '', 'release-phase': '', upload_release: false },
  channel: { build_commit: SHA, channel: 'preview', 'release-phase': '', upload_release: false },
  // Stable Release claiming an unreviewed commit build in its candidate phase.
  claim: { build_commit: '', channel: '', 'release-phase': 'candidate', upload_release: false, tag: 'commit.20261026T180000Z-v0.33.0' },
}
const admitted = labels => ({
  validate: { result: 'success', outputs: Object.fromEntries(labels.map(label => [label, 'true'])) },
})
// Payload snapshots are shared by every later build; only a trusted main push writes them.
const payloadEvents = {
  trusted: { event_name: 'push', ref: 'refs/heads/main', sha: SHA },
  pullRequest: { event_name: 'pull_request', ref: 'refs/heads/main', sha: SHA },
  branch: { event_name: 'push', ref: 'refs/heads/feature', sha: SHA },
}

it('finds a release and a commit leg for every native target, a release leg per Linux target, and the payload producer', () => {
  const legs = desktopLegs.map(([, job]) => `${targetOf(job)}:${job['cache-mode']}`).sort()
  const targets = ['darwin-arm64', 'win32-arm64', 'win32-x64']
  // Linux builds only on tag builds, so it has no read-only commit leg.
  expect(legs).toEqual([...targets.flatMap(target => [`${target}:read`, `${target}:write`]),
    'linux-arm64:write', 'linux-x64:write'].sort())
  expect(cacheUsers(payload)).toHaveLength(1)
})

it.each([
  ...desktopLegs.map(([id, job]) => [id, job, 'desktop', 'scripts/bundles/desktop.py']),
  ...cacheUsers(payload).map(([id, job]) => [id, job, 'payload-test', 'scripts/bundles/native_build.py']),
])('%s restores, admits and saves candidates before consuming them', (id, job, producer, driver) => {
  const cacheMode = job['cache-mode']
  if (cacheMode) {
    expect(job.needs).toEqual(['validate'])
    // Only the release branch writes the shared cache; commit and channel
    // builds of unreviewed inputs run the read-only leg.
    const needs = admitted(targetOf(job))
    const isLinuxOnly = targetOf(job).every(label => label.startsWith('linux-'))
    expect(evaluate(job.if, { inputs: dispatches.candidate, needs })).toBe(cacheMode === 'write')
    expect(evaluate(job.if, { inputs: dispatches.claim, needs })).toBe(cacheMode === 'read')
    if (!isLinuxOnly) {
      expect(evaluate(job.if, { inputs: dispatches.commit, needs })).toBe(cacheMode === 'read')
      expect(evaluate(job.if, { inputs: dispatches.channel, needs })).toBe(cacheMode === 'read')
    }
  }
  const cacheSteps = job.steps.filter(step => step.uses === BUILD_CACHE)
  expect(cacheSteps.map(step => step.with.phase)).toEqual(['restore', 'save'])
  const [restore, upload] = cacheSteps
  const prepare = job.steps.find(step => step.id === 'prepare')
  const builds = job.steps.filter(step => step.run?.includes(driver) && step.run.includes('--prepared '))
  expect(prepare).toBeDefined()
  expect(builds).not.toHaveLength(0)
  expect(prepare.run).toContain(driver)
  expect(prepare.run).toContain('--prepare-only')
  // Admission runs on warm hits too; a failed preparation must fail the job.
  for (const step of [restore, prepare, ...builds]) {
    expect(step.if).toBeUndefined()
    expect(step['continue-on-error']).toBeUndefined()
  }
  expect(job.steps.indexOf(prepare)).toBeGreaterThan(job.steps.indexOf(restore))
  expect(job.steps.indexOf(upload)).toBeGreaterThan(job.steps.indexOf(prepare))
  for (const build of builds) {
    expect(job.steps.indexOf(build)).toBeGreaterThan(job.steps.indexOf(upload))
    expect(build.run).not.toContain('--prepare-only')
  }
  expect(restore.with.producer).toBe(producer)
  // The cache action must see the checkout in its own filesystem. On the host
  // both the relative checkout and github.workspace work; in a job container
  // the latter names a host path that isn't mounted there (actions/runner#2185).
  const hostCheckout = '/runner/work/project/project'
  const checkout = job.container ? '/__w/project/project' : hostCheckout
  const source = restore.with.source.replace('${{ github.workspace }}', hostCheckout)
  expect(posix.resolve(checkout, source)).toBe(checkout)
  expect(upload.with).toEqual({
    ...restore.with,
    phase: 'save',
    key: `\${{ steps.${restore.id}.outputs.cache-key }}`,
  })
  // No cache-hit gate: immutable underfilled snapshots must be replaceable.
  // A failed/cancelled preparation cannot publish; later build failure cannot
  // discard an already-saved candidate snapshot.
  const saves = (context, outcome = 'success') => evaluate(upload.if, {
    ...context, steps: { prepare: { outcome } }, status: { failure: outcome !== 'success' },
  })
  const trusted = cacheMode
    ? { inputs: dispatches.candidate }
    : { inputs: { ref: '' }, github: payloadEvents.trusted }
  expect(saves(trusted)).toBe(true)
  expect(saves(trusted, 'failure')).toBe(false)
  expect(evaluate(upload.if, { ...trusted, steps: { prepare: { outcome: 'success' } },
    status: { cancelled: true, success: false } })).toBe(false)
  const isLinuxOnly = cacheMode && targetOf(job).every(label => label.startsWith('linux-'))
  const untrusted = cacheMode
    ? isLinuxOnly
      ? [{ inputs: { tag: 'commit.20261026T180000Z-v0.33.0' } }, { inputs: { tag: 'channel.20261026T180000Z-v0.33.0' } }]
      : [{ inputs: dispatches.commit }, { inputs: dispatches.channel }]
    : [
        { inputs: { ref: '' }, github: payloadEvents.pullRequest },
        { inputs: { ref: '' }, github: payloadEvents.branch },
        { inputs: { ref: 'b'.repeat(40) }, github: payloadEvents.trusted },
      ]
  for (const context of untrusted) {
    expect(saves(context)).toBe(false)
  }
})

it('each selection gate joins exactly one target\'s two trust branches after admission', () => {
  // Trust branches are the admitted build legs that declare a cache mode. They
  // are found by mode, not by cache action: Termux's legs use no desktop cache.
  const legs = Object.fromEntries(Object.entries(desktop.jobs)
    .filter(([, job]) => job['cache-mode'] && String(job.needs) === 'validate'))
  const gates = Object.values(desktop.jobs).filter(job => job.env?.SELECTED_BUILD_SUCCEEDED)
  // A read-only branch reaches the rest of the release only through its gate.
  const joined = gates.flatMap(gate => gate.needs)
  for (const id of Object.keys(legs).filter(id => legs[id]['cache-mode'] === 'read')) {
    expect(joined.filter(other => other === id), id).toHaveLength(1)
  }
  const switches = Object.keys(desktop.jobs.validate.outputs)
  for (const gate of gates) {
    const [admission, ...rest] = gate.needs
    expect(admission).toBe('validate')
    const branches = rest.filter(id => id in legs)
    const stagers = rest.filter(id => !(id in legs))
    expect(branches.map(id => legs[id]?.['cache-mode']).sort()).toEqual(['read', 'write'])
    expect(stagers).toHaveLength(1)
    const [stagerId] = stagers
    const stager = desktop.jobs[stagerId]
    const commitLeg = branches.find(id => legs[id]['cache-mode'] === 'read')
    expect(stager['cache-mode']).toBe('read')
    expect(stager.needs).toEqual(['validate', commitLeg])
    // One admission switch opens the gate, and both branches run on it alone.
    const [label, ...others] = switches.filter(output =>
      evaluate(gate.if, { inputs: dispatches.candidate, needs: admitted([output]) }))
    expect(label).toBeDefined()
    expect(others).toEqual([])
    for (const id of branches) {
      const inputs = legs[id]['cache-mode'] === 'write' ? dispatches.candidate : dispatches.commit
      expect(evaluate(legs[id].if, { inputs, needs: admitted([label]) }), id).toBe(true)
      expect(evaluate(legs[id].if, { inputs, needs: admitted([]) }), id).toBe(false)
    }
    // Commit claims require the fresh controller-only staging job; other modes skip it.
    const stagerNeeds = { ...admitted([label]), [commitLeg]: { result: 'success' } }
    expect(evaluate(stager.if, { inputs: dispatches.claim, needs: stagerNeeds }), stagerId).toBe(true)
    expect(evaluate(stager.if, { inputs: dispatches.candidate, needs: stagerNeeds }), stagerId).toBe(false)
    expect(evaluate(stager.if, { inputs: dispatches.commit, needs: stagerNeeds }), stagerId).toBe(false)
    // The gate runs always() to judge a skipped branch, so it must still
    // refuse a failed admission itself.
    const needs = admitted([label])
    expect(evaluate(gate.if, { inputs: dispatches.candidate,
      needs: { validate: { ...needs.validate, result: 'failure' } } })).toBe(false)
  }
})
