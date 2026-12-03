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
            else:
                raise SystemExit('Disabled provider was fetched')
        """))
        executable.chmod(0o755)

    def fetch(self, providers):
        environment = dict(os.environ)
        environment['PATH'] = self.directory.name + os.pathsep + environment['PATH']
        environment['TEST_PROVIDERS'] = json.dumps(providers)
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--timeout', '0.3'],
            capture_output=True, text=True, env=environment, timeout=5, check=True,
        )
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

    def test_no_enabled_providers_returns_empty_list(self):
        self.assertEqual(self.fetch([{'provider': 'disabled', 'enabled': False}]), [])


if __name__ == '__main__':
    unittest.main()
