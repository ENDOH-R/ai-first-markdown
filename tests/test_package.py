"""Distribution checks that do not require a browser or a network connection."""
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock
import warnings
import zipfile

from scripts.package import (
    BINDINGS,
    DOCS,
    ROOT,
    SITE,
    archive_bytes,
    check_bindgen_version,
    notices,
    verify,
    verify_deterministic,
)


class DistributionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.archive = self.root / "test.zip"
        self.destination = self.root / "empty"
        self.files = {"site/viewer/ai1stmd_bg.wasm": b"\0asm\1\0\0\0",
                      "site/index.md": b"# Sample", "LICENSE-MIT": b"license"}

    def pack(self, files):
        self.archive.write_bytes(archive_bytes(files))

    def raw_pack(self, entries):
        with zipfile.ZipFile(self.archive, "w") as bundle:
            for path, data in entries:
                bundle.writestr(path, data)

    def test_only_site_is_deployed(self):
        self.pack(self.files)
        site = verify(self.archive, self.files, self.destination)
        self.assertEqual((site / "index.md").read_bytes(), b"# Sample")
        self.assertFalse((site / "LICENSE-MIT").exists())

    def test_rejects_extra_missing_changed_and_invalid_wasm(self):
        for files in [
            {**self.files, "site/.env": b"draft"},
            {key: value for key, value in self.files.items() if key != "LICENSE-MIT"},
            {**self.files, "site/index.md": b"changed"},
            {**self.files, "site/viewer/ai1stmd_bg.wasm": b"invalid"},
        ]:
            with self.subTest(paths=list(files)), tempfile.TemporaryDirectory() as tmp:
                self.pack(files)
                expected = files if b"invalid" in files.values() else self.files
                with self.assertRaises(ValueError):
                    verify(self.archive, expected, Path(tmp) / "empty")

    def test_rejects_unsafe_and_duplicate_zip_entries(self):
        unsafe = ["../escape", "/absolute", "site\\index.md",
                  "site//index.md", "site/./index.md", "site/bad\nname"]
        for name in unsafe:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                self.raw_pack([(name, b"data")])
                with self.assertRaises(ValueError):
                    verify(self.archive, {name: b"data"}, Path(tmp) / "empty")

        with tempfile.TemporaryDirectory() as tmp:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(self.archive, "w") as bundle:
                    bundle.writestr("site/index.md", b"one")
                    bundle.writestr("site/index.md", b"two")
            with self.assertRaises(ValueError):
                verify(self.archive, {"site/index.md": b"two"}, Path(tmp) / "empty")

        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(self.archive, "w") as bundle:
                bundle.writestr("site/", b"")
            with self.assertRaises(ValueError):
                verify(self.archive, {"site/": b""}, Path(tmp) / "empty")

        with tempfile.TemporaryDirectory() as tmp:
            entry = zipfile.ZipInfo("site/link")
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            with zipfile.ZipFile(self.archive, "w") as bundle:
                bundle.writestr(entry, b"target")
            with self.assertRaises(ValueError):
                verify(self.archive, {"site/link": b"target"}, Path(tmp) / "empty")

    def test_archive_is_deterministic(self):
        first = archive_bytes(self.files)
        second = archive_bytes(self.files)
        self.assertEqual(first, second)
        self.archive.write_bytes(first)
        verify_deterministic(self.archive, self.files)
        self.archive.write_bytes(first + b"changed")
        with self.assertRaises(ValueError):
            verify_deterministic(self.archive, self.files)
        with self.assertRaises(ValueError):
            archive_bytes({"site/empty": b""})

    def test_security_headers_are_declared(self):
        headers = (ROOT / "site" / "_headers").read_text(encoding="utf-8")
        self.assertIn("/*", headers.splitlines())
        for line in (
            "X-Content-Type-Options: nosniff",
            "Referrer-Policy: strict-origin-when-cross-origin",
            "Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()",
            "X-Frame-Options: DENY",
            "Content-Security-Policy: frame-ancestors 'none'",
        ):
            self.assertIn(line, headers)

    def test_site_manifest_covers_existing_public_files(self):
        self.assertEqual(len(SITE), len(set(SITE)))
        for name in SITE:
            self.assertTrue((ROOT / "site" / name).is_file(), name)
            self.assertNotIn("..", Path(name).parts)
        for name in BINDINGS:
            self.assertNotIn("viewer/" + name, SITE)
        for name in DOCS:
            self.assertTrue((ROOT / name).is_file(), name)

    def test_bindgen_version_error_is_actionable(self):
        with mock.patch("scripts.package.subprocess.check_output",
                        side_effect=FileNotFoundError):
            with self.assertRaisesRegex(RuntimeError, "Install wasm-bindgen 0.2.131"):
                check_bindgen_version("wasm-bindgen 0.2.131")
        with mock.patch("scripts.package.subprocess.check_output",
                        return_value="wasm-bindgen 0.2.130\n"):
            with self.assertRaisesRegex(RuntimeError, "found wasm-bindgen 0.2.130"):
                check_bindgen_version("wasm-bindgen 0.2.131")

    def test_dependency_requires_license_text_and_preserves_notice(self):
        package = dict(id="dep", name="dep", version="1", license="MIT",
                       manifest_path=str(self.root / "Cargo.toml"))
        metadata = dict(workspace_members=[], packages=[package])
        with self.assertRaises(ValueError):
            notices(metadata)
        (self.root / "LICENSE").write_text("license text")
        (self.root / "NOTICE").write_text("credit text")
        result = notices(metadata)
        for text in (b"dep 1", b"license text", b"credit text"):
            self.assertIn(text, result)

    def test_dependency_can_use_an_explicit_license_file(self):
        package = dict(id="dep", name="dep", version="1", license="MIT",
                       license_file="CUSTOM-LICENSE",
                       manifest_path=str(self.root / "Cargo.toml"))
        (self.root / "CUSTOM-LICENSE").write_text("custom license text")
        result = notices(dict(workspace_members=[], packages=[package]))
        self.assertIn(b"custom license text", result)


if __name__ == "__main__":
    unittest.main()
