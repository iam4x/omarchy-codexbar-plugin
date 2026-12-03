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


if __name__ == '__main__':
    unittest.main()
