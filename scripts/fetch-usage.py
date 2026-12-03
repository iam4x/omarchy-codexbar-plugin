#!/usr/bin/env python3

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
import re
import signal
import subprocess
import sys
import urllib.request


ENV_COMMAND_TIMEOUT = 15
CLAUDE_USAGE_URL = "https://api.anthropic.com/api/oauth/usage?cedar_ember=1"
CLAUDE_REQUEST_TIMEOUT = 15
MAX_CLAUDE_RESETS = 50


def config_path():
    root = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(root, "iam4x.codexbar", "provider-env.json")


def load_provider_env(path):
    """Read {provider: {ENV_VAR: [command, args...]}} from the optional config file."""
    try:
        with open(path) as handle:
            config = json.load(handle)
    except FileNotFoundError:
        return {}
    if not isinstance(config, dict) or not all(
        isinstance(variables, dict) and all(
            isinstance(name, str) and isinstance(command, list) and command
            and all(isinstance(part, str) for part in command)
            for name, command in variables.items()
        )
        for variables in config.values()
    ):
        raise ValueError(f"{path} must map providers to {{ENV_VAR: [command, args...]}}.")
    return config


def resolve_env(variables):
    environment = dict(os.environ)
    for name, command in variables.items():
        try:
            result = run_command(command, ENV_COMMAND_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"Command for {name} did not finish within {ENV_COMMAND_TIMEOUT} seconds.")
        except OSError as error:
            raise RuntimeError(f"Command for {name} failed: {error}")
        value = result.stdout.strip()
        if result.returncode or not value:
            detail = result.stderr.strip().splitlines()[-1:] or [f"exit code {result.returncode}"]
            raise RuntimeError(f"Command for {name} failed: {detail[0]}")
        environment[name] = value
    return environment


def run_codexbar(arguments, timeout, environment=None):
    return run_command(["codexbar", *arguments], timeout, environment)


def run_command(command, timeout, environment=None):
    with subprocess.Popen(
        command,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise
        return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def error_record(provider, message):
    return [{"provider": provider, "error": {"message": message}}]


def parse_time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def claude_reset_expirations(cedar_ember, now):
    """Expiry of each Claude limit reset available at `now`, as CodexBar counts them.

    Returns None when the account is not eligible. Each entry is an ISO-8601
    string, or None for a reset that never expires.
    """
    if not isinstance(cedar_ember, dict) or cedar_ember.get("eligible") is not True:
        return None
    grants = cedar_ember.get("grants")
    if not isinstance(grants, list):
        return None
    expirations = []
    for grant in grants:
        if not isinstance(grant, dict) or grant.get("paused") is not False:
            continue
        left = grant.get("resets_left")
        if not isinstance(left, int) or isinstance(left, bool) or left <= 0:
            continue
        starts = parse_time(grant.get("starts_at"))
        ends = parse_time(grant.get("ends_at"))
        if grant.get("starts_at") is not None and starts is None:
            continue
        if grant.get("ends_at") is not None and ends is None:
            continue
        if (starts and starts > now) or (ends and ends <= now):
            continue
        if len(expirations) + left > MAX_CLAUDE_RESETS:
            return None
        value = ends.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ends else None
        expirations.extend([value] * left)
    return expirations


def claude_version(environment):
    command = (environment or os.environ).get("CLAUDE_CLI_PATH") or "claude"
    try:
        result = run_command([command, "--version"], ENV_COMMAND_TIMEOUT, environment)
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"\b(\d+\.\d+\.\d+)\b", result.stdout)
    return match.group(1) if result.returncode == 0 and match else None


def claude_oauth_token(environment):
    token = (environment or os.environ).get("CODEXBAR_CLAUDE_OAUTH_TOKEN", "").strip()
    if token:
        return token
    root = (environment or os.environ).get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    try:
        with open(os.path.join(root, ".credentials.json")) as handle:
            token = json.load(handle).get("claudeAiOauth", {}).get("accessToken", "")
    except (OSError, ValueError, AttributeError):
        return None
    return token.strip() if isinstance(token, str) and token.strip() else None


def fetch_claude_resets(environment):
    """Read Claude limit resets directly.

    CodexBar 0.85 identifies itself as Claude Code 2.1.0, and Anthropic only
    returns resets to newer clients, so CodexBar never reports them.
    """
    token = claude_oauth_token(environment)
    version = claude_version(environment) if token else None
    if not token or not version:
        return None
    request = urllib.request.Request(CLAUDE_USAGE_URL, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "anthropic-beta": "oauth-2025-04-20",
        "User-Agent": f"claude-cli/{version} (external, cli)",
    })
    try:
        with urllib.request.urlopen(request, timeout=CLAUDE_REQUEST_TIMEOUT) as response:
            payload = json.load(response)
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return claude_reset_expirations(payload.get("cedar_ember"), datetime.now(timezone.utc))


def has_reset_detail(usage):
    details = usage.get("details") if isinstance(usage, dict) else None
    return isinstance(details, list) and any(
        isinstance(section, dict) and isinstance(section.get("rows"), list) and any(
            isinstance(row, dict) and row.get("label") == "Limit Reset Credits"
            for row in section["rows"]
        )
        for section in details
    )


def add_claude_resets(records, environment):
    usable = [
        record for record in records
        if not record.get("error") and isinstance(record.get("usage"), dict)
    ]
    if not usable or any(has_reset_detail(record["usage"]) for record in usable):
        return records
    expirations = fetch_claude_resets(environment)
    if expirations:
        for record in usable:
            record["pluginResetCredits"] = {"available": len(expirations), "expirations": expirations}
    return records


def fetch_provider(provider, timeout, variables=None):
    environment = None
    if variables:
        try:
            environment = resolve_env(variables)
        except RuntimeError as error:
            return error_record(provider, str(error))
    try:
        result = run_codexbar(
            ["usage", "--provider", provider, "--format", "json", "--json-only"], timeout, environment
        )
    except subprocess.TimeoutExpired:
        return error_record(provider, f"CodexBar did not respond within {timeout:g} seconds.")
    except OSError as error:
        return error_record(provider, str(error))

    try:
        records = json.loads(result.stdout)
        if isinstance(records, list) and records and all(
            isinstance(record, dict) and record.get("provider") == provider
            for record in records
        ):
            if provider == "claude":
                records = add_claude_resets(records, environment)
            return records
    except ValueError:
        pass

    if result.returncode < 0:
        message = f"CodexBar exited with signal {signal.Signals(-result.returncode).name}."
    elif result.returncode:
        message = f"CodexBar exited with code {result.returncode}."
    else:
        message = "CodexBar returned an invalid provider response."
    return error_record(provider, message)


def main():
    parser = argparse.ArgumentParser(description="Fetch enabled CodexBar providers independently.")
    parser.add_argument("--timeout", type=float, default=90, help="Timeout per provider in seconds")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    try:
        result = run_codexbar(["config", "providers", "--json"], 5)
        result.check_returncode()
        settings = json.loads(result.stdout)
        if not isinstance(settings, list) or not all(
            isinstance(row, dict) and isinstance(row.get("provider"), str)
            for row in settings
        ):
            raise ValueError("CodexBar returned an invalid provider list.")
        providers = [row["provider"] for row in settings if row.get("enabled") is True]
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f"Could not read enabled CodexBar providers: {error}", file=sys.stderr)
        return 1

    try:
        provider_env = load_provider_env(config_path())
    except (OSError, ValueError) as error:
        print(f"Could not read plugin config: {error}", file=sys.stderr)
        return 1

    records = []
    if providers:
        with ThreadPoolExecutor(max_workers=len(providers)) as pool:
            for rows in pool.map(
                lambda provider: fetch_provider(provider, args.timeout, provider_env.get(provider)),
                providers,
            ):
                records.extend(rows)
    print(json.dumps(records))
    return 0


if __name__ == "__main__":
    sys.exit(main())
