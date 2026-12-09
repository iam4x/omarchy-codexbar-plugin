import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "fetch-usage.py"


class FetchUsageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        executable = Path(self.directory.name) / "codexbar"
        executable.write_text(textwrap.dedent("""\
            #!/usr/bin/env python3
            import json
            import os
            import signal
            import sys
            import time

            if sys.argv[1:3] == ['config', 'providers']:
                print(os.environ['TEST_PROVIDERS'])
                sys.exit(0)
            provider = sys.argv[sys.argv.index('--provider') + 1]
            if provider == 'claude':
                time.sleep(60)
            elif provider == 'grok':
                os.kill(os.getpid(), signal.SIGTERM)
            elif provider == 'cursor':
                print(json.dumps([{'provider': provider, 'error': {'message': 'Login expired.'}}]))
                sys.exit(1)
            elif provider == 'codex':
                print(json.dumps([{'provider': provider, 'usage': {'primary': {'usedPercent': 25}}}]))
            elif provider == 'token':
                token = os.environ.get('TEST_TOKEN', '')
                print(json.dumps([{'provider': provider, 'usage': {'token': token}}]))
            else:
                raise SystemExit('Disabled provider was fetched')
        """))
        executable.chmod(0o755)

    def run_fetch(self, providers, config=None):
        environment = dict(os.environ)
        environment['PATH'] = self.directory.name + os.pathsep + environment['PATH']
        environment['TEST_PROVIDERS'] = json.dumps(providers)
        environment['XDG_CONFIG_HOME'] = self.directory.name
        environment['XDG_STATE_HOME'] = self.directory.name
        environment.pop('TEST_TOKEN', None)
        if config is not None:
            path = Path(self.directory.name) / 'iam4x.codexbar' / 'provider-env.json'
            path.parent.mkdir(exist_ok=True)
            path.write_text(config if isinstance(config, str) else json.dumps(config))
        return subprocess.run(
            [sys.executable, str(SCRIPT), '--timeout', '0.3'],
            capture_output=True, text=True, env=environment, timeout=5,
        )

    def fetch(self, providers, config=None):
        result = self.run_fetch(providers, config)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_provider_failures_preserve_usage_and_error_records(self):
        providers = [
            {'provider': provider, 'enabled': provider != 'disabled'}
            for provider in ['codex', 'claude', 'cursor', 'grok', 'disabled']
        ]
        rows = self.fetch(providers)
        self.assertEqual([row['provider'] for row in rows], ['codex', 'claude', 'cursor', 'grok'])
        self.assertEqual(rows[0]['usage']['primary']['usedPercent'], 25)
        self.assertIn('did not respond', rows[1]['error']['message'])
        self.assertEqual(rows[2]['error']['message'], 'Login expired.')
        self.assertIn('SIGTERM', rows[3]['error']['message'])

    def test_provider_env_commands_set_variables_for_that_provider_only(self):
        echo = [sys.executable, '-c', 'print("secret-token")']
        rows = self.fetch(
            [{'provider': 'token', 'enabled': True}, {'provider': 'codex', 'enabled': True}],
            {'token': {'TEST_TOKEN': echo}, 'codex': {}},
        )
        self.assertEqual(rows[0]['usage']['token'], 'secret-token')
        self.assertEqual(rows[1]['usage']['primary']['usedPercent'], 25)

    def test_failed_env_command_becomes_provider_error(self):
        fail = [sys.executable, '-c', 'import sys; sys.exit("ssh: connect timed out")']
        rows = self.fetch(
            [{'provider': 'token', 'enabled': True}, {'provider': 'codex', 'enabled': True}],
            {'token': {'TEST_TOKEN': fail}},
        )
        self.assertEqual(rows[0]['error']['message'], 'Command for TEST_TOKEN failed: ssh: connect timed out')
        self.assertEqual(rows[1]['usage']['primary']['usedPercent'], 25)

    def test_invalid_config_fails_with_message(self):
        result = self.run_fetch([{'provider': 'codex', 'enabled': True}], {'codex': {'X': 'not a list'}})
        self.assertEqual(result.returncode, 1)
        self.assertIn('Could not read plugin config', result.stderr)

    def test_no_enabled_providers_returns_empty_list(self):
        self.assertEqual(self.fetch([{'provider': 'disabled', 'enabled': False}]), [])


def load_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location('fetch_usage', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ClaudeResetTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone
        self.module = load_script()
        self.now = datetime(2026, 12, 3, tzinfo=timezone.utc)

    def grant(self, **overrides):
        grant = {
            'id': 'secret', 'resets_left': 1, 'paused': False,
            'starts_at': '2026-11-10T21:30:00+00:00', 'ends_at': '2026-12-10T22:00:00+00:00',
        }
        grant.update(overrides)
        return grant

    def test_counts_available_grants_like_codexbar(self):
        cedar = {'eligible': True, 'grants': [
            self.grant(ends_at='2027-03-09T07:59:00+00:00', resets_left=2),
            self.grant(),
            self.grant(paused=True),
            self.grant(resets_left=0),
            self.grant(starts_at='2026-12-05T00:00:00Z'),
            self.grant(ends_at='2026-12-01T00:00:00Z'),
            self.grant(ends_at='garbage'),
            self.grant(ends_at=None),
            'bad',
        ]}
        self.assertEqual(self.module.claude_reset_expirations(cedar, self.now), [
            '2027-03-09T07:59:00Z', '2027-03-09T07:59:00Z', '2026-12-10T22:00:00Z', None,
        ])

    def test_ineligible_accounts_have_no_resets(self):
        cedar = {'eligible': False, 'ineligible_reason': 'cli_version', 'grants': [self.grant()]}
        self.assertIsNone(self.module.claude_reset_expirations(cedar, self.now))
        self.assertIsNone(self.module.claude_reset_expirations(None, self.now))

    def test_adds_resets_only_when_codexbar_has_none(self):
        self.module.fetch_claude_resets = lambda environment: ['2026-12-10T22:00:00Z']
        records = self.module.add_claude_resets([{'provider': 'claude', 'usage': {}}], None)
        self.assertEqual(records[0]['pluginResetCredits'], {
            'available': 1, 'expirations': ['2026-12-10T22:00:00Z'],
        })

        detail = {'details': [{'rows': [{'label': 'Limit Reset Credits', 'value': '1 available'}]}]}
        records = self.module.add_claude_resets([{'provider': 'claude', 'usage': detail}], None)
        self.assertNotIn('pluginResetCredits', records[0])

        records = self.module.add_claude_resets([{'provider': 'claude', 'error': {'message': 'x'}}], None)
        self.assertNotIn('pluginResetCredits', records[0])


class ClaudeRateLimitTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        previous = os.environ.get('XDG_STATE_HOME')
        os.environ['XDG_STATE_HOME'] = self.directory.name
        self.addCleanup(lambda: os.environ.__setitem__('XDG_STATE_HOME', previous)
                        if previous is not None else os.environ.pop('XDG_STATE_HOME', None))
        self.module = load_script()
        self.module.claude_oauth_token = lambda environment: 'token'
        self.module.claude_version = lambda environment: '2.1.339'
        self.now = datetime.now(timezone.utc)
        self.requests = 0

    def respond(self, status, headers=None, body=b'{}'):
        import io
        import urllib.error
        from email.message import Message

        def urlopen(request, timeout):
            self.requests += 1
            if status == 200:
                return io.BytesIO(body)
            message = Message()
            for name, value in (headers or {}).items():
                message[name] = value
            raise urllib.error.HTTPError(request.full_url, status, 'Error', message, io.BytesIO(body))

        self.module.urllib.request.urlopen = urlopen

    def codexbar(self, records):
        self.codexbar_calls = 0

        def run(arguments, timeout, environment=None):
            self.codexbar_calls += 1
            return subprocess.CompletedProcess(arguments, 0, json.dumps(records), '')

        self.module.run_codexbar = run

    def test_retry_after_seconds_and_dates(self):
        from datetime import timedelta
        self.assertEqual(self.module.parse_retry_after('1741', self.now), self.now + timedelta(seconds=1741))
        later = (self.now + timedelta(hours=1)).replace(microsecond=0)
        self.assertEqual(
            self.module.parse_retry_after(later.strftime('%a, %d %b %Y %H:%M:%S GMT'), self.now), later)
        fallback = self.now + timedelta(seconds=self.module.CLAUDE_DEFAULT_RETRY_AFTER)
        self.assertEqual(self.module.parse_retry_after(None, self.now), fallback)
        self.assertEqual(self.module.parse_retry_after('garbage', self.now), fallback)

    def test_rate_limit_replaces_cli_parse_error_and_pauses_requests(self):
        self.codexbar([{'provider': 'claude', 'source': 'auto', 'error': {
            'kind': 'provider', 'code': 1, 'message': 'Could not parse Claude usage: Missing Current session.'}}])
        self.respond(429, {'Retry-After': '1741'},
                     b'{"error":{"type":"rate_limit_error","message":"Rate limited."}}')

        rows = self.module.fetch_provider('claude', 5)
        self.assertIn('rate limiting Claude usage requests (HTTP 429)', rows[0]['error']['message'])
        self.assertEqual(rows[0]['error']['code'], 1)
        self.assertEqual((self.codexbar_calls, self.requests), (1, 1))

        rows = self.module.fetch_provider('claude', 5)
        self.assertIn('HTTP 429', rows[0]['error']['message'])
        self.assertEqual((self.codexbar_calls, self.requests), (1, 1))

    def test_rate_limit_pauses_only_the_token_it_hit(self):
        self.codexbar([{'provider': 'claude', 'error': {'message': 'Missing Current session.'}}])
        self.respond(429, {'Retry-After': '1741'})
        self.module.fetch_provider('claude', 5)
        self.codexbar([{'provider': 'claude', 'usage': {}}])
        self.respond(200)
        self.module.claude_oauth_token = lambda environment: 'other-token'
        rows = self.module.fetch_provider('claude', 5)
        self.assertEqual(rows, [{'provider': 'claude', 'usage': {}}])
        self.assertEqual(self.codexbar_calls, 1)

    def test_other_http_errors_show_the_endpoint_message(self):
        self.codexbar([{'provider': 'claude', 'error': {'message': 'Missing Current session.'}}])
        self.respond(401, body=b'{"error":{"type":"authentication_error","message":"Invalid bearer token"}}')
        rows = self.module.fetch_provider('claude', 5)
        self.assertEqual(rows[0]['error']['message'],
                         'Claude usage request failed (HTTP 401): Invalid bearer token')
        self.assertIsNone(self.module.read_claude_cooldown(self.now, 'token'))

    def test_working_endpoint_keeps_codexbar_error(self):
        self.codexbar([{'provider': 'claude', 'error': {'message': 'Missing Current session.'}}])
        self.respond(200)
        rows = self.module.fetch_provider('claude', 5)
        self.assertEqual(rows[0]['error']['message'], 'Missing Current session.')

    def test_rate_limited_reset_lookup_keeps_usage_and_pauses_next_fetch(self):
        self.codexbar([{'provider': 'claude', 'usage': {}}])
        self.respond(429, {'Retry-After': '60'})
        rows = self.module.fetch_provider('claude', 5)
        self.assertEqual(rows, [{'provider': 'claude', 'usage': {}}])
        self.assertIsNotNone(self.module.read_claude_cooldown(self.now, 'token'))
        self.assertIsNone(self.module.read_claude_cooldown(self.now, 'other-token'))
        rows = self.module.fetch_provider('claude', 5)
        self.assertIn('HTTP 429', rows[0]['error']['message'])
        self.assertEqual((self.codexbar_calls, self.requests), (1, 1))


class AntigravityFetchTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.module = load_script()

        codexbar = Path(self.directory.name) / "codexbar"
        codexbar.write_text(textwrap.dedent("""\
            #!/usr/bin/env python3
            import json
            import os
            import sys

            if sys.argv[1:3] == ['config', 'providers']:
                print(os.environ['TEST_PROVIDERS'])
                sys.exit(0)
            provider = sys.argv[sys.argv.index('--provider') + 1]
            if provider == 'antigravity':
                raise SystemExit('CodexBar should not be called for antigravity')
            print(json.dumps([{'provider': provider, 'usage': {'primary': {'usedPercent': 25}}}]))
        """))
        codexbar.chmod(0o755)

        agy = Path(self.directory.name) / "agy"
        agy.write_text(textwrap.dedent("""\
            #!/usr/bin/env python3
            import os
            import sys
            import time

            assert sys.argv[1:] == ['usage', '--json'], sys.argv
            mode = os.environ.get('TEST_AGY_MODE', 'ok')
            if mode == 'timeout':
                time.sleep(60)
            elif mode == 'unauthenticated':
                print('Error: Please sign in to view account usage.', file=sys.stderr)
                sys.exit(1)
            elif mode == 'invalid':
                print('not-json')
            else:
                print(os.environ['TEST_AGY_STDOUT'])
        """))
        agy.chmod(0o755)

    def run_fetch(self, providers, agy_mode='ok', agy_stdout='', config=None):
        environment = dict(os.environ)
        environment['PATH'] = self.directory.name + os.pathsep + environment['PATH']
        environment['TEST_PROVIDERS'] = json.dumps(providers)
        environment['TEST_AGY_MODE'] = agy_mode
        environment['TEST_AGY_STDOUT'] = agy_stdout
        environment['XDG_CONFIG_HOME'] = self.directory.name
        environment.pop('AGY_CLI_PATH', None)
        if config is not None:
            path = Path(self.directory.name) / 'iam4x.codexbar' / 'provider-env.json'
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(config))
        return subprocess.run(
            [sys.executable, str(SCRIPT), '--timeout', '0.3'],
            capture_output=True, text=True, env=environment, timeout=5,
        )

    def test_fetches_antigravity_via_agy_cli_when_enabled(self):
        payload = {
            'command': {
                'name': 'usage',
                'data': {
                    'groups': [
                        {
                            'name': 'Gemini',
                            'buckets': [
                                {
                                    'id': 'gemini-5h',
                                    'name': '5h',
                                    'window': '5h',
                                    'remaining_fraction': 0.75,
                                    'reset_time': '2026-12-07T15:00:00Z',
                                },
                                {
                                    'id': 'gemini-weekly',
                                    'name': 'Weekly',
                                    'window': 'weekly',
                                    'reset_time': '2026-12-12T00:00:00Z',
                                },
                                {
                                    'id': 'gemini-disabled',
                                    'name': 'Disabled',
                                    'disabled': True,
                                    'remaining_fraction': 0.5,
                                },
                            ],
                        },
                        {
                            'name': 'Claude & GPT',
                            'buckets': [
                                {
                                    'id': '3p-5h',
                                    'name': '5h',
                                    'window': '5h',
                                    'remaining_fraction': 0.4,
                                    'reset_time': '2026-12-07T14:00:00Z',
                                },
                            ],
                        },
                    ],
                },
            },
        }
        result = self.run_fetch(
            [{'provider': 'antigravity', 'enabled': True}, {'provider': 'codex', 'enabled': True}],
            agy_stdout=json.dumps(payload),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual([row['provider'] for row in rows], ['antigravity', 'codex'])
        ag = rows[0]
        self.assertEqual(ag['source'], 'agy-cli')
        windows = ag['usage']['extraRateWindows']
        self.assertEqual([w['id'] for w in windows], ['gemini-5h', 'gemini-weekly', '3p-5h'])
        self.assertEqual([w['title'] for w in windows], ['Gemini · 5h', 'Gemini · Weekly', 'Claude & GPT · 5h'])
        self.assertEqual([w['window']['usedPercent'] for w in windows], [25.0, 100.0, 60.0])
        self.assertEqual([w['window']['windowMinutes'] for w in windows], [300, 10080, 300])
        self.assertEqual(windows[0]['window']['resetsAt'], '2026-12-07T15:00:00Z')

    def test_unique_model_bucket_names_keep_concise_titles(self):
        payload = {
            'groups': [
                {
                    'name': 'Gemini Models',
                    'buckets': [
                        {'id': 'pro', 'name': 'Gemini Pro', 'window': '5h', 'remaining_fraction': 0.8},
                        {'id': 'flash', 'name': 'Gemini Flash', 'window': '5h', 'remaining_fraction': 1.0},
                    ],
                },
            ],
        }
        rows = self.module.parse_antigravity_usage(payload)
        windows = rows[0]['usage']['extraRateWindows']
        self.assertEqual([w['title'] for w in windows], ['Gemini Pro (5h)', 'Gemini Flash (5h)'])
        self.assertEqual([w['window']['resetsAt'] for w in windows], [None, None])

    def test_agy_errors_and_timeouts_become_provider_error_records(self):
        result = self.run_fetch(
            [{'provider': 'antigravity', 'enabled': True}, {'provider': 'codex', 'enabled': True}],
            agy_mode='unauthenticated',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual(rows[0]['provider'], 'antigravity')
        self.assertEqual(rows[0]['error']['message'], 'Please sign in to view account usage.')
        self.assertEqual(rows[1]['usage']['primary']['usedPercent'], 25)

        timed_out = self.run_fetch(
            [{'provider': 'antigravity', 'enabled': True}],
            agy_mode='timeout',
        )
        self.assertEqual(timed_out.returncode, 0, timed_out.stderr)
        rows = json.loads(timed_out.stdout)
        self.assertIn('did not respond', rows[0]['error']['message'])

    def test_empty_buckets_returns_error(self):
        rows = self.module.parse_antigravity_usage({'command': {'data': {'groups': [{'name': 'Gemini', 'buckets': []}]}}})
        self.assertEqual(rows[0]['error']['message'], 'Antigravity CLI returned no quota windows.')


if __name__ == '__main__':
    unittest.main()
