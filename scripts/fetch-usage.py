#!/usr/bin/env python3

import argparse
import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import math
import os
import re
import signal
import subprocess
import sys
import urllib.error
import urllib.request


ENV_COMMAND_TIMEOUT = 15
CLAUDE_USAGE_URL = "https://api.anthropic.com/api/oauth/usage?cedar_ember=1"
CLAUDE_REQUEST_TIMEOUT = 15
MAX_CLAUDE_RESETS = 50
CLAUDE_DEFAULT_RETRY_AFTER = 600


def config_path():
    root = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(root, "iam4x.codexbar", "provider-env.json")


def state_path():
    root = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(root, "iam4x.codexbar", "claude-rate-limit.json")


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


class ClaudeRateLimited(Exception):
    def __init__(self, until):
        super().__init__(until)
        self.until = until


class ClaudeUsageError(Exception):
    pass


def parse_retry_after(value, now):
    """Time Anthropic allows the next request, from a Retry-After header."""
    value = (value or "").strip()
    until = None
    if value.isdigit():
        until = now + timedelta(seconds=int(value))
    elif value:
        try:
            until = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            until = None
        if until is not None and until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
    if until is None or until <= now:
        until = now + timedelta(seconds=CLAUDE_DEFAULT_RETRY_AFTER)
    return until


def token_fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def read_claude_cooldown(now, token):
    """Retry-After time saved for this token, if it has not passed yet."""
    try:
        with open(state_path()) as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or state.get("token") != token_fingerprint(token):
        return None
    until = parse_time(state.get("until"))
    return until if until and until > now else None


def write_claude_cooldown(until, token):
    path = state_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temporary = path + ".tmp"
        with open(temporary, "w") as handle:
            json.dump({
                "token": token_fingerprint(token),
                "until": until.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }, handle)
        os.replace(temporary, path)
    except OSError:
        pass


def rate_limit_message(until):
    return (
        "Anthropic is rate limiting Claude usage requests (HTTP 429). "
        f"Next try after {until.astimezone().strftime('%H:%M')}."
    )


def request_claude_usage(environment):
    """Call Anthropic's usage endpoint as the installed Claude Code does.

    Returns None without a token or Claude version. Raises ClaudeRateLimited on
    HTTP 429 and records the Retry-After time so no request is sent before it,
    and ClaudeUsageError when the request fails for another reason.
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
    except urllib.error.HTTPError as error:
        with error:
            if error.code == 429:
                until = parse_retry_after(error.headers.get("Retry-After"), datetime.now(timezone.utc))
                write_claude_cooldown(until, token)
                raise ClaudeRateLimited(until)
            detail = http_error_detail(error)
        raise ClaudeUsageError(f"Claude usage request failed (HTTP {error.code}): {detail}")
    except (OSError, ValueError) as error:
        raise ClaudeUsageError(f"Claude usage request failed: {error}")
    if not isinstance(payload, dict):
        raise ClaudeUsageError("Claude usage request returned an unexpected payload.")
    return payload


def http_error_detail(error):
    try:
        body = json.loads(error.read() or b"{}")
        message = body.get("error", {}).get("message")
    except (OSError, ValueError, AttributeError):
        message = None
    return message if isinstance(message, str) and message else error.reason


def fetch_claude_resets(environment):
    """Read Claude limit resets directly.

    CodexBar 0.85 identifies itself as Claude Code 2.1.0, and Anthropic only
    returns resets to newer clients, so CodexBar never reports them.
    """
    try:
        payload = request_claude_usage(environment)
    except (ClaudeRateLimited, ClaudeUsageError):
        return None
    if payload is None:
        return None
    return claude_reset_expirations(payload.get("cedar_ember"), datetime.now(timezone.utc))


def explain_claude_error(records, environment):
    """Replace CodexBar's Claude error with the usage endpoint's own answer.

    CodexBar's auto source falls back to scraping `claude /usage` when the OAuth
    endpoint fails, then reports only the fallback's parse error. Asking the
    endpoint once shows the real cause, such as a rate limit.
    """
    try:
        request_claude_usage(environment)
    except ClaudeRateLimited as limited:
        message = rate_limit_message(limited.until)
    except ClaudeUsageError as error:
        message = str(error)
    else:
        return records
    for record in records:
        if record.get("error"):
            record["error"] = {**record["error"], "message": message}
    return records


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


def parse_window_minutes(value):
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text:
        return None
    named = {
        "5h": 300,
        "5-hour": 300,
        "5 hour": 300,
        "5 hours": 300,
        "daily": 1440,
        "day": 1440,
        "weekly": 10080,
        "week": 10080,
        "monthly": 43200,
        "month": 43200,
    }
    if text in named:
        return named[text]
    match = re.fullmatch(r"(\d+)\s*-?\s*(m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days|w|wk|wks|week|weeks)", text)
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2)
    if unit.startswith("m"):
        return amount
    if unit.startswith("h"):
        return amount * 60
    if unit.startswith("d"):
        return amount * 1440
    if unit.startswith("w"):
        return amount * 10080
    return None


def antigravity_quota_data(payload):
    if not isinstance(payload, dict):
        return None
    command = payload.get("command")
    if isinstance(command, dict) and isinstance(command.get("data"), dict):
        return command["data"]
    if isinstance(payload.get("data"), dict):
        return payload["data"]
    if isinstance(payload.get("groups"), list):
        return payload
    return None


def antigravity_error_message(payload):
    if not isinstance(payload, dict):
        return None
    for container in (payload, payload.get("command")):
        if not isinstance(container, dict):
            continue
        error = container.get("error")
        if isinstance(error, str) and error.strip():
            return error.strip()
        if isinstance(error, dict):
            for key in ("message", "short_error"):
                value = error.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return None


def antigravity_bucket_title(group_name, bucket_name, window, include_group):
    label = bucket_name or window
    if bucket_name and window and window.lower() not in bucket_name.lower():
        label = f"{bucket_name} ({window})"
    if include_group and group_name and group_name.lower() not in label.lower():
        return f"{group_name} · {label}" if label else group_name
    return label or group_name


def parse_antigravity_usage(payload):
    error = antigravity_error_message(payload)
    if error:
        return error_record("antigravity", error)

    data = antigravity_quota_data(payload)
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return error_record("antigravity", "Antigravity CLI returned an invalid response.")

    raw_buckets = []
    name_groups = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        group_name = group.get("name").strip() if isinstance(group.get("name"), str) else ""
        buckets = group.get("buckets")
        if not isinstance(buckets, list):
            continue
        for bucket in buckets:
            if not isinstance(bucket, dict) or bucket.get("disabled") is True:
                continue
            bucket_name = bucket.get("name").strip() if isinstance(bucket.get("name"), str) else ""
            if bucket_name:
                name_groups.setdefault(bucket_name.lower(), set()).add(group_name.lower())
            raw_buckets.append((group_name, bucket))

    extra_windows = []
    for index, (group_name, bucket) in enumerate(raw_buckets):
        remaining_raw = bucket.get("remaining_fraction", 0.0)
        if not isinstance(remaining_raw, (int, float)) or isinstance(remaining_raw, bool) or not math.isfinite(remaining_raw):
            continue
        remaining = max(0.0, min(1.0, float(remaining_raw)))
        used_percent = round((1.0 - remaining) * 100.0, 2)

        bucket_id = bucket.get("id").strip() if isinstance(bucket.get("id"), str) and bucket.get("id").strip() else f"antigravity-{index}"
        bucket_name = bucket.get("name").strip() if isinstance(bucket.get("name"), str) else ""
        window = bucket.get("window").strip() if isinstance(bucket.get("window"), str) else ""
        window_minutes = (
            parse_window_minutes(window)
            or parse_window_minutes(bucket_name)
            or parse_window_minutes(bucket_id.rsplit("-", 1)[-1])
        )
        include_group = (
            not bucket_name
            or (bool(window) and bucket_name.lower() == window.lower())
            or len(name_groups.get(bucket_name.lower(), set())) > 1
        )
        title = antigravity_bucket_title(group_name, bucket_name, window, include_group) or bucket_id

        resets_at = bucket.get("reset_time")
        if not isinstance(resets_at, str) or not resets_at.strip():
            resets_at = None
        else:
            resets_at = resets_at.strip()

        window_entry = {"usedPercent": used_percent, "resetsAt": resets_at}
        if window_minutes is not None:
            window_entry["windowMinutes"] = window_minutes

        extra_windows.append({
            "id": bucket_id,
            "title": title,
            "window": window_entry,
        })

    if not extra_windows:
        return error_record("antigravity", "Antigravity CLI returned no quota windows.")

    record = {
        "provider": "antigravity",
        "source": "agy-cli",
        "usage": {"extraRateWindows": extra_windows},
    }
    credits = data.get("credits") if isinstance(data, dict) else None
    if (
        isinstance(credits, dict)
        and isinstance(credits.get("remaining_credits"), (int, float))
        and not isinstance(credits.get("remaining_credits"), bool)
        and credits["remaining_credits"] > 0
    ):
        record["credits"] = {
            "remaining": credits["remaining_credits"],
            "creditsAvailable": True,
            "balanceReadSucceeded": True,
        }
    return [record]


def fetch_antigravity(timeout, environment=None):
    command = (environment or os.environ).get("AGY_CLI_PATH") or "agy"
    try:
        result = run_command([command, "usage", "--json"], timeout, environment)
    except subprocess.TimeoutExpired:
        return error_record("antigravity", f"Antigravity CLI did not respond within {timeout:g} seconds.")
    except OSError as error:
        return error_record("antigravity", str(error))

    try:
        payload = json.loads(result.stdout)
    except ValueError:
        payload = None

    if payload is not None:
        if result.returncode == 0 or antigravity_error_message(payload):
            return parse_antigravity_usage(payload)

    if result.returncode < 0:
        message = f"Antigravity CLI exited with signal {signal.Signals(-result.returncode).name}."
    elif result.returncode:
        output = (result.stderr or result.stdout).strip()
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        if lines:
            message = re.sub(r"^Error:\s*", "", lines[-1])
        else:
            message = f"Antigravity CLI exited with code {result.returncode}."
    else:
        message = "Antigravity CLI returned an invalid response."
    return error_record("antigravity", message)


def fetch_provider(provider, timeout, variables=None):
    environment = None
    if variables:
        try:
            environment = resolve_env(variables)
        except RuntimeError as error:
            return error_record(provider, str(error))
    if provider == "claude":
        token = claude_oauth_token(environment)
        until = token and read_claude_cooldown(datetime.now(timezone.utc), token)
        if until:
            return error_record(provider, rate_limit_message(until))
    if provider == "antigravity":
        return fetch_antigravity(timeout, environment)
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
                if any(record.get("error") for record in records):
                    return explain_claude_error(records, environment)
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
