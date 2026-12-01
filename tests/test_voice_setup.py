"""Small local archives exercise installation without GitHub or TTS dependencies."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import unittest
from unittest.mock import patch
import zipfile

from scripts.voice.setup_voice import install_model, sha256


class InstallModelTests(unittest.TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        base = Path(self.root.name)
        self.dest, self.archive = base / "voice", base / "pack.zip"
        with zipfile.ZipFile(self.archive, "w") as z:
            z.writestr("pip/test.bin", b"test vector")
        self.lock = {"pack": "pip", "sha256": sha256(self.archive),
                     "size": self.archive.stat().st_size,
                     "files": {"test.bin": hashlib.sha256(b"test vector").hexdigest()}}

    def test_verified_local_pack_reused_without_network(self):
        installed = install_model(self.dest, self.lock, self.archive)
        with patch("scripts.voice.setup_voice.fetch", side_effect=AssertionError("unexpected download")):
            self.assertEqual(install_model(self.dest, self.lock), installed)
        self.assertEqual((installed / "test.bin").read_bytes(), b"test vector")

    def test_bad_archive_or_contents_never_activate(self):
        for lock in (dict(self.lock, sha256="0"*64), dict(self.lock, files={"test.bin": "0"*64})):
            with self.assertRaises(ValueError):
                install_model(self.dest, lock, self.archive)
            self.assertFalse((self.dest / "pip").exists())

    def test_existing_modified_pack_is_not_overwritten(self):
        installed = install_model(self.dest, self.lock, self.archive)
        (installed / "test.bin").write_bytes(b"local change")
        with self.assertRaises(ValueError):
            install_model(self.dest, self.lock, self.archive)
        self.assertEqual((installed / "test.bin").read_bytes(), b"local change")
