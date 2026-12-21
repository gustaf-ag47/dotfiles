"""bin/hermes-remote runs Hermes on the gateway host over ssh."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'bin/hermes-remote'


def remote_words(remote, program):
    """Split a remote command line the way the remote shell would."""
    return subprocess.run(
        ['bash', '-c', f'{program}() {{ printf "%s\\n" "$@"; }}; {remote}'],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()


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

    def test_default_attaches_to_persistent_hermes_window(self):
        flag, host, remote = self.run_script()
        self.assertEqual((flag, host), ('-T', 'skrubben'))
        self.assertEqual(
            remote_words(remote, 'tmux'),
            ['new-session', '-A', '-s', 'hermes', '-n', 'hermes', 'hermes', 'chat', '--cli'],
        )

    def test_new_starts_a_separate_chat(self):
        _, _, remote = self.run_script('new', '--continue')
        self.assertEqual(remote_words(remote, 'hermes'), ['chat', '--cli', '--continue'])

    def test_passes_subcommand_and_quotes_arguments(self):
        _, host, remote = self.run_script('-z', "it's a test", host='other')
        self.assertEqual(host, 'other')
        self.assertEqual(remote_words(remote, 'hermes'), ['-z', "it's a test"])


if __name__ == '__main__':
    unittest.main()
