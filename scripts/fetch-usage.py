#!/usr/bin/env python3

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import signal
import subprocess
import sys


def run_codexbar(arguments, timeout):
    with subprocess.Popen(
        ["codexbar", *arguments],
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


def fetch_provider(provider, timeout):
    try:
        result = run_codexbar(
            ["usage", "--provider", provider, "--format", "json", "--json-only"], timeout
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

    records = []
    if providers:
        with ThreadPoolExecutor(max_workers=len(providers)) as pool:
            for rows in pool.map(lambda provider: fetch_provider(provider, args.timeout), providers):
                records.extend(rows)
    print(json.dumps(records))
    return 0


if __name__ == "__main__":
    sys.exit(main())
