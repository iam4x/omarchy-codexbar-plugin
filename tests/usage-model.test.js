process.env.TZ = 'UTC'
const assert = require('node:assert/strict')
const UsageModel = require('../UsageModel.js')

const now = Date.parse('2026-08-25T00:00:00Z')

function record(provider, usage, source) {
  return JSON.stringify([{ provider, source: source || provider + '-source', usage }])
}

function parse(json) {
  const result = UsageModel.parsePayload(json, now)
  assert.equal(result.ok, true)
  return result
}

function grokBotExtra(usedPercent, resetsAt) {
  return {
    id: 'cursor-grok-bot',
    title: 'Grok Bot',
    window: { usedPercent, resetsAt }
  }
}

{
  const result = parse(record('codex', {
    secondary: { usedPercent: 65, resetsAt: '2026-08-31T00:00:00Z' }
  }))
  const row = result.providers[0]
  assert.equal(row.kind, 'usage')
  assert.equal(row.remainingPercent, 35)
  assert.equal(row.remainingLabel, '35%')
  assert.equal(row.resetLabel, '6d 0h')
  assert.equal(row.tooltip, undefined)
  assert.equal(row.selectedWindow.kind, 'secondary')
}

{
  const result = parse(record('codex', {
    primary: { usedPercent: 65, resetsAt: '2026-08-30T16:00:00Z' }
  }))
  assert.equal(result.providers[0].resetLabel, '5d 16h')
}

{
  const result = parse(record('claude', {
    primary: { usedPercent: 20, resetsAt: '2026-08-26T00:00:00Z' },
    secondary: { usedPercent: 80, resetsAt: '2026-08-30T00:00:00Z' }
  }))
  assert.equal(result.providers[0].selectedWindow.kind, 'secondary')
  assert.equal(result.providers[0].remainingPercent, 20)
}

{
  const result = parse(record('codex', {
    primary: { usedPercent: 10, resetsAt: '2026-08-26T00:00:00Z' },
    extraRateWindows: [
      {
        id: 'spark',
        title: 'Spark five-hour',
        window: { usedPercent: 90, resetsAt: '2026-08-25T12:00:00Z' }
      }
    ]
  }))
  const row = result.providers[0]
  assert.equal(row.selectedWindow.kind, 'extra')
  assert.equal(row.selectedWindow.id, 'spark')
  assert.equal(row.remainingPercent, 10)
}

{
  const result = parse(record('cursor', {
    primary: { usedPercent: 10, resetsAt: '2026-08-26T00:00:00Z' },
    secondary: { usedPercent: 20, resetsAt: '2026-08-27T00:00:00Z' },
    tertiary: { usedPercent: 30, resetsAt: '2026-08-28T00:00:00Z' },
    extraRateWindows: [
      {
        id: 'cursor-generic',
        title: 'Cursor generic',
        window: { usedPercent: 80, resetsAt: '2026-08-29T00:00:00Z' }
      },
      grokBotExtra(95, '2026-08-30T00:00:00Z')
    ]
  }))
  assert.deepEqual(result.providers.map(row => row.provider), ['cursor'])

  const grokBuild = result.providers[0]
  assert.deepEqual(grokBuild.windows.map(window => window.id), [
    'primary',
    'secondary',
    'tertiary',
    'cursor-generic',
    'cursor-grok-bot'
  ])
  const grokBot = grokBuild.windows[4]
  assert.equal(grokBot.title, 'Grok Bot')
  assert.equal(grokBot.remainingPercent, 5)
  assert.equal(grokBot.resetLabel, '5d 0h')
  assert.equal(grokBuild.selectedWindow, grokBot)
  assert.equal(grokBuild.remainingPercent, 5)
}

{
  const result = parse(record('cursor', {
    primary: { usedPercent: 25, resetsAt: '2026-08-26T00:00:00Z' }
  }))
  assert.deepEqual(result.providers.map(row => row.provider), ['cursor'])
  assert.equal(result.providers[0].windows.some(window => window.id === 'cursor-grok-bot'), false)
}

{
  const result = parse(record('cursor', {
    primary: { usedPercent: 20, resetsAt: '2026-08-26T00:00:00Z' },
    extraRateWindows: [
      {
        id: 'cursor-grok-bot-preview',
        title: 'Grok Bot preview',
        window: { usedPercent: 90, resetsAt: '2026-08-27T00:00:00Z' }
      }
    ]
  }))
  assert.deepEqual(result.providers.map(row => row.provider), ['cursor'])
  assert.equal(result.providers[0].selectedWindow.id, 'cursor-grok-bot-preview')
  assert.equal(result.providers[0].selectedWindow.kind, 'extra')
}

{
  const result = parse(record('cursor', {
    primary: { usedPercent: 25, resetsAt: '2026-08-26T00:00:00Z' },
    extraRateWindows: [
      {
        id: 'cursor-grok-bot',
        title: 'Malformed Grok Bot',
        window: { usedPercent: '95', resetsAt: '2026-08-30T00:00:00Z' }
      }
    ]
  }))
  assert.deepEqual(result.providers.map(row => row.provider), ['cursor'])
  assert.deepEqual(result.providers[0].windows.map(window => window.id), ['primary'])
}

{
  const result = parse(record('cursor', {
    extraRateWindows: [grokBotExtra(70, '2026-08-30T00:00:00Z')]
  }))
  assert.deepEqual(result.providers.map(row => row.provider), ['cursor'])
  assert.deepEqual(result.providers[0].windows.map(window => window.title), ['Grok Bot'])
  assert.equal(result.providers[0].remainingPercent, 30)
}

{
  const result = parse(JSON.stringify([
    {
      provider: 'cursor',
      source: 'account-1',
      usage: {
        primary: { usedPercent: 20, resetsAt: '2026-08-26T00:00:00Z' },
        extraRateWindows: [grokBotExtra(60, '2026-08-28T00:00:00Z')]
      }
    },
    {
      provider: 'cursor',
      source: 'account-2',
      usage: {
        secondary: { usedPercent: 90, resetsAt: '2026-08-27T00:00:00Z' },
        extraRateWindows: [grokBotExtra(95, '2026-08-29T00:00:00Z')]
      }
    }
  ]))
  assert.deepEqual(result.providers.map(row => row.provider), ['cursor'])
  assert.equal(result.providers[0].source, 'account-1')
  assert.deepEqual(
    result.providers[0].windows.filter(window => window.id === 'cursor-grok-bot').map(window => window.remainingPercent),
    [40, 5]
  )
  assert.equal(result.providers[0].windows.length, 4)
  assert.equal(result.providers[0].selectedWindow.usedPercent, 95)
}

{
  const result = parse(record('codex', {
    primary: { usedPercent: 25, resetsAt: '2026-08-26T00:00:00Z' },
    extraRateWindows: [grokBotExtra(95, '2026-08-30T00:00:00Z')]
  }))
  assert.deepEqual(result.providers.map(row => row.provider), ['codex'])
  assert.equal(result.providers[0].selectedWindow.id, 'cursor-grok-bot')
}

{
  const result = UsageModel.parsePayload(JSON.stringify([{
    provider: 'grok',
    source: 'grok-cli-proxy',
    error: 'Login expired'
  }]), now)
  const row = result.providers[0]
  assert.equal(result.ok, true)
  assert.equal(row.kind, 'error')
  assert.equal(row.icon, 'grok')
  assert.equal(row.remainingLabel, '--%')
  assert.equal(row.resetLabel, '--')
  assert.equal(row.tooltip, undefined)
}

{
  const parsed = parse(record('codex', {
    secondary: { usedPercent: 30, resetsAt: '2026-08-31T00:00:00Z' }
  }))
  const previous = {
    state: 'ready',
    providers: parsed.providers,
    observedAtMs: now,
    attemptedAtMs: now,
    message: ''
  }
  const stale = UsageModel.fromProcessResult(previous, 0, '{broken', '', now + 1000)
  assert.equal(stale.state, 'stale')
  assert.equal(stale.providers[0].remainingLabel, '70%')
  assert.match(stale.message, /invalid JSON/)
}

{
  const result = UsageModel.parsePayload('[]', now)
  assert.equal(result.ok, true)
  assert.equal(result.state, 'empty')
  assert.equal(result.providers.length, 0)
}

{
  const payload = JSON.stringify([
    { provider: 'codex', usage: { primary: { usedPercent: 25, resetsAt: null } } },
    { provider: 'cursor', error: { message: 'Not logged in to Cursor.' } }
  ])
  const result = UsageModel.fromProcessResult(UsageModel.emptySnapshot(), 1, payload, '', now)
  assert.equal(result.state, 'ready')
  assert.equal(result.providers[0].remainingLabel, '75%')
  assert.equal(result.providers[1].kind, 'error')
}

{
  assert.equal(UsageModel.providerIcon('codex'), 'codex')
  assert.equal(UsageModel.providerIcon('openai'), 'openai')
  assert.equal(UsageModel.providerIcon('grok'), 'grok')
  assert.equal(UsageModel.providerIcon('grok-bot'), 'grok-bot')
  assert.equal(UsageModel.providerIcon('new-provider'), '')
  assert.equal(UsageModel.providerIcon(''), '')
}

{
  const result = UsageModel.parsePayload(JSON.stringify([
    { provider: 'codex', source: 'account-1', usage: { primary: { usedPercent: 25, resetsAt: '2026-08-26T00:00:00Z' } } },
    { provider: 'codex', source: 'account-2', usage: { secondary: { usedPercent: 90, resetsAt: '2026-08-27T00:00:00Z' } } }
  ]), now)
  assert.equal(result.ok, true)
  assert.equal(result.providers.length, 1)
  assert.equal(result.providers[0].selectedWindow.kind, 'secondary')
  assert.equal(result.providers[0].remainingPercent, 10)
}

{
  const result = parse(JSON.stringify([{
    provider: 'codex',
    source: 'oauth',
    rateWindowLabels: { secondary: 'Weekly' },
    pace: {
      primary: { deltaPercent: 19, expectedUsedPercent: 15 },
      secondary: { deltaPercent: 1, expectedUsedPercent: 120 },
      tertiary: { deltaPercent: -3 },
      spark: { deltaPercent: -13, expectedUsedPercent: 95 }
    },
    credits: { remaining: 24.5, creditsAvailable: true, balanceReadSucceeded: true },
    usage: {
      loginMethod: 'plus',
      accountEmail: 'me@example.com',
      primary: { usedPercent: 34, windowMinutes: 300, resetsAt: '2026-08-25T04:14:00Z' },
      secondary: { usedPercent: 68, windowMinutes: 10080, resetsAt: '2026-08-27T05:00:00Z' },
      tertiary: { usedPercent: 5, windowMinutes: 77, resetsAt: '2026-08-27T05:00:00Z' },
      extraRateWindows: [
        { id: 'spark', title: 'Spark', window: { usedPercent: 82, resetsAt: '2026-08-25T00:30:00Z' } }
      ],
      providerCost: { period: 'Extra usage', currencyCode: 'Credits', limit: 50, used: 12.25 },
      codexResetCredits: { availableCount: 1 },
      details: [
        { title: 'Usage breakdown', rows: [{ label: 'Build', value: '9%' }, { label: 7 }] },
        { title: 'Empty', rows: [] }
      ]
    }
  }]))
  const row = result.providers[0]
  assert.deepEqual(row.windows.map(window => window.title), ['5h', 'Weekly', 'Tertiary', 'Spark'])
  assert.deepEqual(row.windows.map(window => window.windowMinutes), [300, 10080, 77, null])

  assert.deepEqual(row.windows.map(window => window.pace), [
    { expectedUsedPercent: 15 },
    { expectedUsedPercent: 100 },
    null,
    { expectedUsedPercent: 95 }
  ])

  assert.equal(row.info.displayName, 'Codex')
  assert.deepEqual(row.info.sections, [
    {
      title: 'Credits',
      rows: [
        { label: 'Credits balance', value: '24.50' },
        { label: 'Extra usage', value: '12.25 / 50 Credits' }
      ]
    },
    { title: 'Limit resets', rows: [{ label: 'Available', value: '1' }] },
    { title: 'Usage breakdown', rows: [{ label: 'Build', value: '9%' }] }
  ])
}

{
  const result = parse(JSON.stringify([{
    provider: 'codex',
    credits: { remaining: 0, creditsAvailable: false },
    usage: {
      primary: { usedPercent: 10, resetsAt: '2026-08-26T00:00:00Z' },
      providerCost: { period: 'Extra usage', limit: 0, used: 0 }
    }
  }]))
  assert.deepEqual(result.providers[0].info.sections, [])
  assert.equal(result.providers[0].windows[0].title, 'Primary')
}

{
  const result = parse(JSON.stringify([{
    provider: 'cursor',
    rateWindowLabels: { primary: 'Total', secondary: 'Cursor', tertiary: 'Third Party' },
    usage: {
      loginMethod: 'Cursor Ultra',
      secondary: { usedPercent: 5, resetsAt: '2026-08-26T00:00:00Z' },
      tertiary: { usedPercent: 15, resetsAt: '2026-08-26T00:00:00Z' },
      primary: { usedPercent: 10, resetsAt: '2026-08-26T00:00:00Z' },
      extraRateWindows: [grokBotExtra(20, '2026-08-30T00:00:00Z')]
    }
  }]))
  assert.equal(result.providers.length, 1)
  assert.equal(result.providers[0].info.displayName, 'Grok Build')
  assert.deepEqual(result.providers[0].windows.map(window => window.title), [
    'Total', 'Grok Build', 'Third Party', 'Grok Bot'
  ])
}

function grokRecord(source) {
  return {
    provider: 'grok',
    source: source,
    rateWindowLabels: { primary: 'Weekly' },
    usage: {
      primary: { usedPercent: 26, windowMinutes: 10080, resetsAt: '2026-09-04T00:00:00Z' },
      details: [{ title: 'Usage breakdown', rows: [{ label: 'Grok Build', value: '26%' }] }]
    }
  }
}

function cursorWithGrokBot(source) {
  return {
    provider: 'cursor',
    source: source,
    usage: {
      primary: { usedPercent: 16, resetsAt: '2026-08-26T00:00:00Z' },
      extraRateWindows: [grokBotExtra(6, '2026-09-05T03:00:00Z')]
    }
  }
}

// Grok Bot stays on Grok Build even when the separate Grok provider is enabled.
for (const records of [
  [cursorWithGrokBot('cursor-source'), grokRecord('grok-cli-proxy')],
  [grokRecord('grok-cli-proxy'), cursorWithGrokBot('cursor-source')]
]) {
  const result = parse(JSON.stringify(records))
  assert.deepEqual(result.providers.map(row => row.provider), records.map(row => row.provider))
  const grok = result.providers.find(row => row.provider === 'grok')
  const grokBuild = result.providers.find(row => row.provider === 'cursor')
  assert.equal(grok.info.displayName, 'Grok')
  assert.deepEqual(grok.windows.map(window => window.title), ['Weekly'])
  assert.deepEqual(grok.info.sections, [
    { title: 'Usage breakdown', rows: [{ label: 'Grok Build', value: '26%' }] }
  ])
  assert.deepEqual(grokBuild.windows.map(window => window.title), ['Primary', 'Grok Bot'])
  assert.equal(grokBuild.windows[1].remainingPercent, 94)
}

{
  const result = UsageModel.parsePayload(JSON.stringify([{
    provider: 'claude',
    error: 'Login expired',
    usage: { loginMethod: 'max' }
  }]), now)
  assert.equal(result.providers[0].info.displayName, 'Claude')
}

{
  const result = parse(JSON.stringify([{
    provider: 'claude',
    rateWindowLabels: { primary: 'Session', secondary: 'Weekly' },
    usage: {
      primary: { usedPercent: 2, windowMinutes: 300, resetsAt: '2026-08-25T05:00:00Z' },
      secondary: { usedPercent: 18, windowMinutes: 10080, resetsAt: '2026-08-31T00:00:00Z' },
      extraRateWindows: [{
        id: 'claude-weekly-scoped-fable',
        title: 'Fable only',
        window: { usedPercent: 10, windowMinutes: 10080, resetsAt: '2026-08-31T00:00:00Z' }
      }]
    }
  }]))
  assert.deepEqual(result.providers[0].windows.map(window => window.title), ['5h', 'Weekly', 'Fable only'])
  assert.equal(result.providers[0].windows[0].windowMinutes, 300)
}

{
  const result = parse(JSON.stringify([{
    provider: 'claude',
    rateWindowLabels: { primary: 'Burst' },
    usage: {
      primary: { usedPercent: 2, windowMinutes: 300, resetsAt: '2026-08-25T05:00:00Z' }
    }
  }]))
  assert.equal(result.providers[0].windows[0].title, 'Burst')
}

{
  const result = parse(JSON.stringify([{
    provider: 'claude',
    rateWindowLabels: { primary: 'Session', secondary: 'Weekly' },
    usage: {
      primary: { usedPercent: 0, windowMinutes: 300, resetsAt: null },
      secondary: { usedPercent: 34, windowMinutes: 10080, resetsAt: '2026-10-03T04:00:00Z' },
      extraRateWindows: [{
        id: 'claude-weekly-scoped-fable',
        title: 'Fable only',
        window: { usedPercent: 10, windowMinutes: 10080, resetsAt: '2026-10-03T04:00:00Z' }
      }]
    }
  }]))
  const windows = result.providers[0].windows
  assert.deepEqual(windows.map(window => window.title), ['5h', 'Weekly', 'Fable only'])
  assert.equal(windows[0].usedPercent, 0)
  assert.equal(windows[0].remainingPercent, 100)
  assert.equal(windows[0].resetsAtMs, null)
  assert.equal(windows[0].resetLabel, '')
  assert.equal(result.providers[0].selectedWindow.title, 'Weekly')
  assert.equal(result.providers[0].remainingLabel, '66%')
}

{
  const result = parse(record('claude', {
    primary: { usedPercent: 0, windowMinutes: 300 }
  }))
  const window = result.providers[0].windows[0]
  assert.equal(window.title, '5h')
  assert.equal(window.remainingPercent, 100)
  assert.equal(result.providers[0].remainingLabel, '100%')
  assert.equal(result.providers[0].resetLabel, '')
  assert.equal(UsageModel.formatResetIn(window.resetsAtMs, now), '')
}

{
  const result = parse(record('claude', {
    primary: { usedPercent: 40, windowMinutes: 300 },
    secondary: { usedPercent: 40, windowMinutes: 10080, resetsAt: '2026-08-31T00:00:00Z' }
  }))
  assert.equal(result.providers[0].selectedWindow.title, 'Weekly')
}

{
  const result = parse(record('claude', {
    primary: { usedPercent: 0, windowMinutes: 300, resetsAt: 'not-a-date' },
    secondary: { usedPercent: 34, windowMinutes: 10080, resetsAt: '2026-10-03T04:00:00Z' }
  }))
  assert.deepEqual(result.providers[0].windows.map(window => window.title), ['Weekly'])
}

{
  assert.equal(UsageModel.displayName('zai'), 'Z.ai')
  assert.equal(UsageModel.displayName('new-provider_name'), 'New Provider Name')
  assert.equal(UsageModel.formatResetIn(now - 1000, now), 'Resets now')
  assert.equal(UsageModel.formatResetIn(now + 59 * 60000, now), 'Resets in 59m')
  assert.equal(UsageModel.formatResetIn(now + (4 * 60 + 14) * 60000, now), 'Resets in 4h 14m')
  assert.equal(UsageModel.formatResetIn(now + (2 * 24 + 5) * 3600000 + 30 * 60000, now), 'Resets in 2d 5h')
}

console.log('usage-model tests passed')

// Codex resets list each available credit's expiry, soonest first.
{
  const result = parse(JSON.stringify([{
    provider: 'codex',
    resetCredits: { available: 2, nextExpiresAt: '2026-09-12T22:36:53Z' },
    usage: {
      primary: { usedPercent: 10, resetsAt: '2026-08-26T00:00:00Z' },
      codexResetCredits: {
        availableCount: 2,
        credits: [
          { status: 'available', expires_at: '2026-09-26T06:08:55Z' },
          { status: 'redeemed', expires_at: '2026-09-01T00:00:00Z' },
          { status: 'available', expires_at: '2026-08-20T00:00:00Z' },
          { status: 'available', expires_at: '2026-09-12T22:36:53Z' }
        ]
      }
    }
  }]))
  assert.deepEqual(result.providers[0].info.sections, [{
    title: 'Limit resets',
    rows: [
      { label: 'Available', value: '2' },
      { label: 'Expires', value: 'Sep 12, 22:36' },
      { label: 'Expires', value: 'Sep 26, 06:08' }
    ]
  }])
}

// Without the inventory, the record summary still gives the next expiry.
{
  const result = parse(JSON.stringify([{
    provider: 'codex',
    resetCredits: { available: 3, nextExpiresAt: '2026-09-12T22:36:53Z' },
    usage: { primary: { usedPercent: 10, resetsAt: '2026-08-26T00:00:00Z' } }
  }]))
  assert.deepEqual(result.providers[0].info.sections, [{
    title: 'Limit resets',
    rows: [
      { label: 'Available', value: '3' },
      { label: 'Next expires', value: 'Sep 12, 22:36' }
    ]
  }])
}

// Claude resets arrive as a detail row; they move into their own section.
{
  const result = parse(JSON.stringify([{
    provider: 'claude',
    usage: {
      secondary: { usedPercent: 19, windowMinutes: 10080, resetsAt: '2026-08-30T04:00:00Z' },
      details: [{
        rows: [
          { label: 'Limit Reset Credits', value: '2 available', secondaryValue: 'Expires Sep 12 at 10:36 PM' },
          { label: 'Other', value: 'x' }
        ]
      }]
    }
  }]))
  assert.deepEqual(result.providers[0].info.sections, [
    {
      title: 'Limit resets',
      rows: [
        { label: 'Available', value: '2' },
        { label: 'Next expires', value: 'Sep 12 at 10:36 PM' }
      ]
    },
    { title: 'Details', rows: [{ label: 'Other', value: 'x' }] }
  ])
}

{
  const result = parse(JSON.stringify([{
    provider: 'claude',
    usage: {
      secondary: { usedPercent: 19, resetsAt: '2026-08-30T04:00:00Z' },
      details: [{ rows: [{ label: 'Limit Reset Credits', value: '1 available' }] }]
    }
  }]))
  assert.deepEqual(result.providers[0].info.sections, [
    { title: 'Limit resets', rows: [{ label: 'Available', value: '1' }] }
  ])
}

assert.equal(UsageModel.formatExpiry(Date.parse('2026-12-03T07:05:00Z')), 'Dec 3, 07:05')

// Claude resets read by the fetch script list every expiry; expired ones drop.
{
  const result = parse(JSON.stringify([{
    provider: 'claude',
    pluginResetCredits: {
      available: 3,
      expirations: ['2027-03-09T07:59:00Z', null, '2026-08-20T00:00:00Z', '2026-09-10T22:00:00Z']
    },
    usage: { secondary: { usedPercent: 19, resetsAt: '2026-08-30T04:00:00Z' } }
  }]))
  assert.deepEqual(result.providers[0].info.sections, [{
    title: 'Limit resets',
    rows: [
      { label: 'Available', value: '3' },
      { label: 'Expires', value: 'Sep 10, 22:00' },
      { label: 'Expires', value: 'Mar 9, 07:59' },
      { label: 'Expires', value: 'Never' }
    ]
  }])
}

// Antigravity extraRateWindows from agy usage --json pick the tightest window.
{
  const result = parse(JSON.stringify([{
    provider: 'antigravity',
    source: 'agy-cli',
    usage: {
      extraRateWindows: [
        {
          id: 'gemini-5h',
          title: 'Gemini · 5h',
          window: { usedPercent: 25, windowMinutes: 300, resetsAt: '2026-08-25T05:00:00Z' }
        },
        {
          id: '3p-5h',
          title: 'Claude & GPT · 5h',
          window: { usedPercent: 60, windowMinutes: 300, resetsAt: '2026-08-25T04:00:00Z' }
        }
      ]
    }
  }]))
  const row = result.providers[0]
  assert.equal(row.provider, 'antigravity')
  assert.equal(row.icon, 'antigravity')
  assert.equal(row.info.displayName, 'Antigravity')
  assert.equal(row.remainingPercent, 40)
  assert.equal(row.remainingLabel, '40%')
  assert.equal(row.resetLabel, '0d 4h')
  assert.equal(row.selectedWindow.id, '3p-5h')
  assert.deepEqual(row.windows.map(window => window.title), ['Gemini · 5h', 'Claude & GPT · 5h'])
}

// OpenCode Go from the local OpenCode login reports 5-hour, weekly and monthly windows.
{
  const result = parse(JSON.stringify([{
    provider: 'opencodego',
    source: 'local+cli',
    rateWindowLabels: { primary: '5-hour', secondary: 'Weekly', tertiary: 'Monthly' },
    pace: {
      tertiary: { deltaPercent: 19, expectedUsedPercent: 9, stage: 'farAhead', willLastToReset: false }
    },
    usage: {
      primary: { usedPercent: 0, windowMinutes: 300, resetsAt: '2026-08-25T02:00:00Z' },
      secondary: { usedPercent: 0, windowMinutes: 10080, resetsAt: '2026-08-30T23:59:59Z' },
      tertiary: { usedPercent: 28, windowMinutes: 43200, resetsAt: '2026-09-20T06:00:00Z' }
    }
  }]))
  const row = result.providers[0]
  assert.equal(row.kind, 'usage')
  assert.equal(row.icon, 'opencodego')
  assert.equal(row.info.displayName, 'OpenCode Go')
  assert.equal(row.remainingLabel, '72%')
  assert.equal(row.resetLabel, '26d 6h')
  assert.equal(row.selectedWindow.kind, 'tertiary')
  assert.deepEqual(row.windows.map(window => window.title), ['5-hour', 'Weekly', 'Monthly'])
  assert.equal(row.windows[2].pace.expectedUsedPercent, 9)
}
