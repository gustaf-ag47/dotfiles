"""bin/hermes-remote runs the Hermes CLI on the gateway host over ssh."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'bin/hermes-remote'


class HermesRemoteTests(unittest.TestCase):
    def run_script(self, *args, host=None):
        with tempfile.TemporaryDirectory() as tmp:
            fake_ssh = Path(tmp) / 'ssh'
            fake_ssh.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
            fake_ssh.chmod(0o755)
            env = dict(os.environ, HERMES_SSH=str(fake_ssh))
            env.pop('HERMES_HOST', None)
            if host:
                env['HERMES_HOST'] = host
            out = subprocess.run(
                [str(SCRIPT), *args], env=env, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, check=True,
            ).stdout
        return out.splitlines()

    def test_default_is_interactive_chat_on_skrubben(self):
        self.assertEqual(self.run_script(), ['-T', 'skrubben', 'hermes chat --cli'])

    def test_passes_subcommand_and_quotes_arguments(self):
        argv = self.run_script('-z', "it's a test", host='other')
        self.assertEqual(argv[:2], ['-T', 'other'])
        remote = argv[2]
        self.assertTrue(remote.startswith('hermes '))
        # The remote shell must see each argument as one word, unchanged.
        words = subprocess.run(
            ['bash', '-c', 'hermes() { printf "%s\\n" "$@"; }; ' + remote],
            capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        self.assertEqual(words, ['-z', "it's a test"])


if __name__ == '__main__':
    unittest.main()
