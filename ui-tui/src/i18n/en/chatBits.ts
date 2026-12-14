// Chat bits: the banner/session panel (branding.tsx), the reasoning + tool
// trail tree (thinking.tsx), transcript rows (messageLine.tsx), the todo
// panel, the queued-messages strip, and the human-facing bootstrap messages
// in entry.tsx. Owned namespace: `chatBits`.
//
// Preserve slash command names and hotkey chords when translating sentences.

export const chatBitsEn = {
  chatBits: {
    branding: {
      scanningSkills: 'scanning skills',
      moreCategories: (count: number) => `(and ${count} more categories…)`,
      moreToolsets: (count: number) => `(and ${count} more toolsets…)`,
      toolsOne: (count: number) => `${count} tool`,
      toolsOther: (count: number) => `${count} tools`,
      lazy: '(lazy)',
      disabled: 'disabled',
      connecting: 'connecting',
      configured: 'configured',
      failed: 'failed',
      noSystemPrompt: 'No system prompt loaded.',
      sessionDetails: 'Session details',
      sessionLabel: 'Session: ',
      availableTools: 'Available Tools',
      availableSkills: 'Available Skills',
      inCategoriesOne: (count: number) => `in ${count} category`,
      inCategoriesOther: (count: number) => `in ${count} categories`,
      systemPrompt: 'System Prompt',
      charsSuffix: (count: string) => `— ${count} chars`,
      mcpServers: 'MCP Servers',
      connected: 'connected',
      // `count` is a number, or '…' while a lazy boot is still counting.
      toolsSummary: (count: number | string) => `${count} tools`,
      skillsSummary: (count: number | string) => `${count} skills`,
      mcpSummary: (count: number) => `${count} MCP`,
      helpHint: '/help for commands',
      commitsBehindOne: (count: number) => `! ${count} commit behind`,
      commitsBehindOther: (count: number) => `! ${count} commits behind`,
      runPrefix: ' - run ',
      toUpdate: ' to update'
    },
    thinking: {
      thinking: 'Thinking',
      toolCalls: 'Tool calls',
      progress: 'Progress',
      spawned: 'Spawned',
      spawnTree: 'Spawn tree',
      activity: 'Activity',
      subagentFallback: (index: number) => `Subagent ${index}`,
      statusQueued: 'queued',
      statusRunning: 'running',
      toolsOne: (count: number) => `${count} tool`,
      toolsOther: (count: number) => `${count} tools`,
      tokShort: (tokens: string) => `${tokens} tok`,
      subtreeTools: (count: number) => `+${count}t sub`,
      // {0} = depth of the spawned children, {1} = total descendants.
      spawnedSuffix: (depth: number, total: number) => `d${depth} · ${total} total`,
      drafting: 'drafting...',
      analyzingToolOutput: 'analyzing tool output…',
      argsHeader: 'Args:',
      approxTokens: (count: string) => `~${count} tokens`,
      approxTotal: (count: string) => `~${count} total`,
      agentsToMonitor: '(/agents to monitor)',
      agentsHint: '(/agents)'
    },
    messageLine: {
      emptyToolResult: '(empty tool result)',
      systemMessage: '(system message)',
      chars: (count: string) => `${count} chars`,
      longMessage: '[long message]',
      /** {0} = 1-based paste number within the message */
      pasteSection: (n: number) => `Pasted text #${n}`,
      /** {0} = line count */
      pasteSectionShowHint: (lines: number) => `${lines} lines · click or Ctrl+P to show`,
      /** {0} = line count */
      pasteSectionHideHint: (lines: number) => `${lines} lines · click or Ctrl+P to hide`,
      response: 'Response'
    },
    todo: {
      title: 'Todo',
      incompleteOne: (pending: number) => `· incomplete · ${pending} still pending`,
      incompleteOther: (pending: number) => `· incomplete · ${pending} still pending/in_progress`
    },
    queued: {
      header: (count: number) => `queued (${count})`,
      editing: (position: number) => ` · editing ${position} · Ctrl+X delete · Esc cancel`,
      more: (count: number) => `…and ${count} more`
    },
    entry: {
      noTty: 'An interactive terminal is required.',
      // {0} = memory level ('high' | 'critical'), {1} = formatted heap size, {2} = dump path.
      memoryDump: (level: string, heap: string, path: string) =>
        `Memory usage is ${level} (${heap}). Heap dump saved to ${path}`,
      dumpFailed: '(failed)',
      exitingOom: 'Exiting to avoid running out of memory. Restart to recover.',
      heapClimbing: (heap: string) =>
        `Memory use is growing quickly (${heap}) — a large tool output or long session may be straining memory`
    }
  }
}
