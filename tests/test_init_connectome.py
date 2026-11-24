"""The downloader must not publish corrupt files or discard a resumable prefix."""
import base64
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.init_connectome import PREFIX, fetch


class ReleaseDownload(unittest.TestCase):
    def test_interruption_then_resume_and_cached_run(self):
        content = b"official-table-content"
        name = "test.feather"
        item = dict(name=name, size=len(content), generation="123", url=PREFIX + name + "?generation=123",
                    md5Hash=base64.b64encode(hashlib.md5(content).digest()).decode())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            final, part = root / name, root / (name + ".part")

            def interrupted(command, **kwargs):
                part.write_bytes(content[:5])
                raise subprocess.CalledProcessError(18, command)

            with patch("scripts.init_connectome.subprocess.run", side_effect=interrupted):
                with self.assertRaises(subprocess.CalledProcessError):
                    fetch(root, item)
            self.assertFalse(final.exists())

            def resume(command, **kwargs):
                self.assertIn("--continue-at", command)
                self.assertEqual(part.read_bytes(), content[:5])
                with part.open("ab") as f:
                    f.write(content[5:])

            with patch("scripts.init_connectome.subprocess.run", side_effect=resume) as curl:
                fetch(root, item)
                fetch(root, item)
                curl.assert_called_once()
            self.assertEqual(final.read_bytes(), content)
            self.assertFalse(part.exists())
            final.write_bytes(b"x" * len(content))
            with self.assertRaisesRegex(ValueError, "已有文件损坏"):
                fetch(root, item)
            self.assertEqual(final.read_bytes(), b"x" * len(content))
