"""Exercise cleanup exclusions with disposable files, never the live scratch."""
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
RULE = ROOT / "config/user-tmpfiles.d/hosts/skrubben/scratch-protected.conf"


@unittest.skipUnless(shutil.which("systemd-tmpfiles"), "requires systemd-tmpfiles")
class ScratchCleanupTests(unittest.TestCase):
    def test_owner_managed_trees_survive_while_disposable_files_are_cleaned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "scratch"
            root.mkdir()
            protected = ("wt-fixture", "obs-dead-rate", "obs-mute-proof")
            for name in (*protected, "disposable"):
                folder = root / name
                folder.mkdir()
                (folder / "evidence").write_text("keep only protected evidence")
            config = pathlib.Path(tmp) / "cleanup.conf"
            config.write_text(
                f"d {root} - - - 0\n"
                + RULE.read_text().replace("/mnt/my_encrypted_nvme/scratch/tmp", str(root))
            )
            subprocess.run(
                ["systemd-tmpfiles", "--user", "--clean", str(config)],
                check=True, capture_output=True, text=True,
            )
            for name in protected:
                self.assertTrue((root / name / "evidence").exists(), name)
            self.assertFalse((root / "disposable").exists())


if __name__ == "__main__":
    unittest.main()
