#!/usr/bin/env python3

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import signal
import subprocess
import sys


ENV_COMMAND_TIMEOUT = 15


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
