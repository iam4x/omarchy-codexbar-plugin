# CodexBar usage for Omarchy

Show enabled CodexBar providers on the right side of the Omarchy top bar.

Each provider displays its icon, remaining usage, and time until reset:

```text
[icon] 35% 5d 16h
```

The plugin reads the enabled provider list from CodexBar. It does not keep a
second provider configuration or handle credentials.

## Install

### 1. Install CodexBar

Install the CLI from the Arch User Repository, then confirm it is available:

```bash
yay -S codexbar-cli
codexbar --version
```

The plugin also needs `python3`, which runs its usage fetcher.

### 2. Enable providers

List the available provider settings:

```bash
codexbar config providers
```

Enable providers that use an existing login:

```bash
codexbar config enable --provider codex
codexbar config enable --provider claude
codexbar config enable --provider antigravity
```

OpenCode Go reads the login saved by `opencode auth login` on this computer,
so it needs no extra credentials:

```bash
codexbar config enable --provider opencodego
```

The separate `opencode` (Zen) provider reads the opencode.ai web dashboard,
which CodexBar supports only on macOS.

For a provider that needs an API key, pass it through standard input:

```bash
PROVIDER_ID=claude
printf '%s' "$PROVIDER_API_KEY" \
  | codexbar config set-api-key --provider "$PROVIDER_ID" --stdin
```

Set `PROVIDER_ID` to the ID shown by `codexbar config providers`. Disable a
provider with:

```bash
codexbar config disable --provider claude
```

Replace `claude` with the provider ID you want to disable.

### 3. Install the plugin

After publishing this repository, install it with:

```bash
omarchy plugin add https://github.com/iam4x/omarchy-codexbar-plugin --enable
```

### 4. Optional: provider credentials from a command

Some providers read credentials from environment variables. For example,
CodexBar uses `CODEXBAR_CLAUDE_OAUTH_TOKEN` for Claude's OAuth source. To set
one from a command at every refresh, create
`~/.config/iam4x.codexbar/provider-env.json`:

```json
{
  "claude": {
    "CODEXBAR_CLAUDE_OAUTH_TOKEN": ["ssh", "-o", "BatchMode=yes", "proxy-host", "jq -r .access_token /path/to/claude-auth.json"]
  }
}
```

Each command runs with a 15-second timeout, without a shell, and only for
that provider. Its trimmed output becomes the variable's value. If it fails,
that provider shows the error and the others still refresh. This is useful
when Claude Code signs in through a proxy that keeps the OAuth login, so
`~/.claude/.credentials.json` has no usable token.

## Local development

From this checkout, create or verify the Omarchy development link:

```bash
./scripts/link-dev.sh
omarchy plugin enable iam4x.codexbar --section right
```

The script links this repository at:

```text
~/.config/omarchy/plugins/iam4x.codexbar
```

For automatic shell rescans while editing, run:

```bash
./scripts/link-dev.sh --watch
```

The watcher requires `inotifywait`. Stop it with `Ctrl-C`. To rescan once:

```bash
omarchy-shell shell rescanPlugins
```

Validate the repository after changing the manifest or plugin files:

```bash
omarchy plugin validate .
```

## What the bar shows

- Remaining usage is `100 - usedPercent`, clamped between `0%` and `100%`.
- Reset time uses whole days and remaining hours, rounded down, such as
  `5d 16h`.
- When a provider exposes multiple rate windows, the widget shows the window
  with the least remaining capacity.
- Provider errors remain visible with `--` values.
- Each provider runs separately with a 90-second timeout. A failed provider
  does not hide usage from the others. Claude's CLI fallback alone can take
  about a minute on Linux.
- Providers without a matching icon use a `?` fallback.
- The widget refreshes on startup and every five minutes. A middle click
  starts a manual refresh. Clicks during an active refresh are ignored.
- Visible provider content pulses gently during a refresh.
- There is no hover tooltip.

## Details panel

A left click opens a panel with one column per provider. Each column shows:

- The provider logo and name.
- Every rate window with its remaining percentage, a meter that drains as
  usage grows, and the time until reset. When CodexBar reports pace, a tick
  marks where the meter should be.
- Credits, spend, and any usage breakdown CodexBar returns.
- Limit resets, when the provider has any, with the expiry date and time of
  each available reset.

CodexBar 0.85 identifies itself to Anthropic as Claude Code 2.1.0, and
Anthropic only returns Claude limit resets to newer clients. The fetch script
therefore reads them itself after each Claude fetch: it sends the version of
your installed `claude` (or `CLAUDE_CLI_PATH`) with the OAuth token from
`CODEXBAR_CLAUDE_OAUTH_TOKEN` or `~/.claude/.credentials.json`. It skips this
when CodexBar already reports resets, and on any failure.

When CodexBar's OAuth request fails, its auto source falls back to scraping
`claude /usage` and reports only that fallback's error, such as `Missing
Current session`. The fetch script then asks the usage endpoint once and shows
its real answer instead, such as an HTTP 401 message. When Anthropic answers
with HTTP 429, the script saves the `Retry-After` time in
`~/.local/state/iam4x.codexbar/claude-rate-limit.json` (or under
`XDG_STATE_HOME`) with a hash of the token. It sends no Claude request with that
token until then, and shows the time of the next try. Requests sent during the
lockout can extend it.

CodexBar's `cursor` provider appears as Grok Build, with Grok Bot usage as its
own meter on that card. Keep using the `cursor` ID in CodexBar commands. The
separate `grok` provider keeps its own card.

For Antigravity, the fetch script calls `agy usage --json` (or `AGY_CLI_PATH`)
directly instead of CodexBar's Antigravity probe, using the signed-in `agy` CLI
session. Enable or disable it through CodexBar like any other provider.

The footer shows the last update time and a refresh button. Press `r` to
refresh or `Esc` to close. The panel also answers IPC:

```bash
qs ipc -p "$OMARCHY_PATH/shell" call iam4x.codexbar toggle
```

The widget hides when CodexBar returns no enabled provider records.

## Troubleshooting

Check the raw CodexBar output first:

```bash
codexbar usage --format json --json-only
```

If that command hangs or crashes, run the plugin's fetcher from this checkout:

```bash
python3 scripts/fetch-usage.py
```

The fetcher preserves provider error records even when CodexBar exits with
a nonzero status. It reports timeouts and crashes as errors for that provider.

Run the regression checks after changing the fetcher or usage model:

```bash
node tests/usage-model.test.js
python3 -B -m unittest discover -s tests -p 'test_*.py'
```

Check that Omarchy discovered the plugin:

```bash
omarchy plugin list --json
```

Inspect recent shell errors when the plugin is listed but missing from the bar:

```bash
qs log -p "$OMARCHY_PATH/shell" --tail 100
```

Check the plugin's current fetch state:

```bash
omarchy-shell iam4x.codexbar.service status
```

For CodexBar provider details, see the
[CodexBar CLI documentation](https://github.com/steipete/CodexBar/blob/main/docs/cli.md).
For the plugin contract, see the
[Omarchy shell plugin documentation](https://github.com/basecamp/omarchy/blob/quattro/docs/omarchy-shell.md).
