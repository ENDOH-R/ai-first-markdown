"""Distribution checks that do not require a browser or a network connection."""
import importlib.util
import inspect
from pathlib import Path
import re
import stat
import sys
import tempfile
import unittest
from unittest import mock
import warnings
import zipfile

from scripts.package import (
    BINDINGS,
    DOCS,
    DOCS_EN,
    HEADERS_CSP,
    LANGUAGES,
    META_CSP,
    PageValueError,
    ROOT,
    SITE,
    archive_bytes,
    archive_name,
    check_bindgen_version,
    check_internal_links,
    check_private_paths,
    check_security_headers,
    check_shell_csp,
    check_shell_language,
    distribution_paths,
    docs_for,
    is_private_path,
    notices,
    page_document,
    page_parameter,
    referenced_path,
    site_source,
    validate_distribution,
    validate_shell_sources,
    verify,
    verify_deterministic,
    workspace_version,
)


def cjk_characters(text):
    return sorted({ch for ch in text
                   if "\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff"})


def distribution_map(language):
    """The files `distribution_files` would pass to `validate_distribution`."""
    files = {}
    for name in distribution_paths(language):
        if name == "THIRD-PARTY-NOTICES.txt":
            data = b"Third-party notices\n"
        elif name.rsplit("/", 1)[-1] in BINDINGS:
            data = b"\0asm\1\0\0\0"
        elif name.startswith("site/"):
            data = site_source(language, name[len("site/"):]).read_bytes()
        else:
            data = (ROOT / name).read_bytes()
        files[name] = data
    return files


def first_meta_csp(html):
    match = re.search(r'<meta http-equiv="Content-Security-Policy"[^>]*>', html)
    if match is None:
        raise AssertionError("shell has no meta CSP")
    return match.group(0)


def load_language_checker():
    """Import tests/browser/check_language.py without running it."""
    browser = ROOT / "tests" / "browser"
    sys.path.insert(0, str(browser))
    try:
        spec = importlib.util.spec_from_file_location(
            "check_language", browser / "check_language.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(browser))


def load_run_tests():
    """Import tests/browser/run_tests.py without starting its harness."""
    browser = ROOT / "tests" / "browser"
    sys.path.insert(0, str(browser))
    try:
        import run_tests
        return run_tests
    finally:
        sys.path.remove(str(browser))


class StubBrowser:
    """Minimal CDP stand-in that answers every evaluate with a fixed value."""

    def __init__(self, answer=True):
        self.answer = answer
        self.expressions = []

    def evaluate(self, session, expression, timeout=None):
        self.expressions.append(expression)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def heading_labels(text):
    """Level 2 and 3 heading labels of a Markdown file, in document order.

    Fenced code blocks are skipped so a `#` comment inside a sample stays body
    text, matching the viewer's Phase 4D table of contents.
    """
    labels = []
    fence = None
    for line in text.splitlines():
        stripped = line.strip()
        if fence is not None:
            if stripped.startswith(fence):
                fence = None
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fence = stripped[:3]
            continue
        match = re.match(r"(#{1,6})[ \t]+(.*?)[ \t]*#*$", stripped)
        if match and len(match.group(1)) in (2, 3):
            labels.append(match.group(2))
    return labels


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
        self.assertIn(f"Content-Security-Policy: {HEADERS_CSP}", headers)
        check_security_headers(headers)

    def test_headers_require_the_complete_csp_and_reject_weakened_duplicates(self):
        headers = (ROOT / "site" / "_headers").read_text(encoding="utf-8")
        expected = f"Content-Security-Policy: {HEADERS_CSP}"
        for broken in (
            headers.replace(expected, "Content-Security-Policy: frame-ancestors 'none'"),
            headers.replace("script-src 'self' 'wasm-unsafe-eval'",
                            "script-src 'self' 'unsafe-eval'"),
            headers.replace("default-src 'self'; ", ""),
            headers.replace(expected, expected + "\n" + expected),
        ):
            with self.subTest(broken=broken.split("Content-Security-Policy: ")[-1]):
                with self.assertRaises(ValueError):
                    check_security_headers(broken)

    def test_both_shells_put_the_exact_meta_csp_before_scripts(self):
        validate_shell_sources()
        for language in LANGUAGES:
            html = site_source(language, "index.html").read_text(encoding="utf-8")
            with self.subTest(language=language):
                check_shell_csp(html, language)
                self.assertIn(f'content="{META_CSP}"', html)
                tag = first_meta_csp(html)
                for broken in (
                    html.replace(tag, "", 1),
                    html.replace("script-src 'self' 'wasm-unsafe-eval'",
                                 "script-src 'self' 'unsafe-eval'", 1),
                    html.replace("<head>",
                                 '<head>\n<script src="./viewer/early.js"></script>', 1),
                    html.replace(tag, "", 1).replace("</head>", "</head>\n" + tag, 1),
                    html.replace(tag, tag + tag, 1),
                ):
                    with self.assertRaises(ValueError):
                        check_shell_csp(broken, language)

    def test_shell_rejects_a_commented_out_or_duplicated_meta_csp(self):
        """A hidden or ambiguous meta tag must not satisfy the policy check."""
        for language in LANGUAGES:
            html = site_source(language, "index.html").read_text(encoding="utf-8")
            tag = first_meta_csp(html)
            cases = {
                "commented out": html.replace(tag, f"<!-- {tag} -->", 1),
                "duplicate attribute": html.replace(
                    tag, f'{tag[:-1]} content="default-src *">', 1),
                "inert container": html.replace(
                    tag, f"<noscript>{tag}</noscript>", 1),
                "template container": html.replace(
                    tag, f"<template>{tag}</template>", 1),
            }
            for label, broken in cases.items():
                with self.subTest(language=language, case=label):
                    self.assertIn(tag[:25], broken)
                    with self.assertRaises(ValueError):
                        check_shell_csp(broken, language)

    def test_headers_reject_a_csp_moved_beneath_another_rule(self):
        """Only the `/*` block governs every response; indentation decides it."""
        headers = (ROOT / "site" / "_headers").read_text(encoding="utf-8")
        line = next(line for line in headers.splitlines()
                    if line.strip() == f"Content-Security-Policy: {HEADERS_CSP}")
        moved = headers.replace(line + "\n", "", 1).replace(
            "/index.md\n", "/index.md\n" + line + "\n", 1)
        self.assertIn(line, moved.splitlines())
        with self.assertRaises(ValueError):
            check_security_headers(moved)
        indented = headers.replace("/*\n", "", 1).replace(
            "/index.md\n", "/index.md\n  /*\n", 1)
        with self.assertRaises(ValueError):
            check_security_headers(indented)

    def test_distribution_rejects_a_missing_meta_or_incomplete_header_csp(self):
        for language in LANGUAGES:
            with self.subTest(language=language):
                files = distribution_map(language)
                validate_distribution(files, language)

                broken_headers = dict(files)
                broken_headers["site/_headers"] = files["site/_headers"].replace(
                    f"Content-Security-Policy: {HEADERS_CSP}".encode(),
                    b"Content-Security-Policy: frame-ancestors 'none'",
                )
                with self.assertRaises(ValueError):
                    validate_distribution(broken_headers, language)

                html = files["site/index.html"].decode("utf-8")
                broken_shell = dict(files)
                broken_shell["site/index.html"] = html.replace(
                    first_meta_csp(html), "", 1).encode("utf-8")
                with self.assertRaises(ValueError):
                    validate_distribution(broken_shell, language)

                text = files["site/_headers"].decode("utf-8")
                line = next(line for line in text.splitlines()
                            if line.strip() == f"Content-Security-Policy: {HEADERS_CSP}")
                moved_headers = dict(files)
                moved_headers["site/_headers"] = text.replace(
                    line + "\n", "", 1).replace(
                    "/index.md\n", "/index.md\n" + line + "\n", 1).encode("utf-8")
                with self.assertRaises(ValueError):
                    validate_distribution(moved_headers, language)

                commented_shell = dict(files)
                commented_shell["site/index.html"] = html.replace(
                    first_meta_csp(html),
                    f"<!-- {first_meta_csp(html)} -->", 1).encode("utf-8")
                with self.assertRaises(ValueError):
                    validate_distribution(commented_shell, language)

    def test_site_manifest_covers_existing_public_files(self):
        self.assertEqual(len(SITE), len(set(SITE)))
        for name in SITE:
            self.assertTrue((ROOT / "site" / name).is_file(), name)
            self.assertNotIn("..", Path(name).parts)
        for name in BINDINGS:
            self.assertNotIn("viewer/" + name, SITE)
        for name in DOCS:
            self.assertTrue((ROOT / name).is_file(), name)

    def test_both_language_manifests_and_sources_exist(self):
        self.assertEqual(set(LANGUAGES), {"ja", "en"})
        for language in LANGUAGES:
            with self.subTest(language=language):
                docs = docs_for(language)
                self.assertEqual(len(docs), len(set(docs)))
                for name in docs:
                    self.assertTrue((ROOT / name).is_file(), name)
                for name in SITE:
                    source = site_source(language, name)
                    self.assertTrue(source.is_file(), source)
                paths = distribution_paths(language)
                self.assertEqual(len(paths), len(set(paths)))
                self.assertIn("SECURITY.md", paths)
                self.assertIn("site/_headers", paths)
                self.assertIn("site/index.html", paths)
                self.assertFalse([path for path in paths if is_private_path(path)])
        self.assertIn("README.ja.md", docs_for("ja"))
        self.assertNotIn("README.ja.md", DOCS_EN)
        self.assertEqual(site_source("en", "index.html"),
                         ROOT / "docs" / "demo-en" / "index.html")
        self.assertEqual(site_source("en", "assets/flow.svg"),
                         ROOT / "docs" / "demo-en" / "assets" / "flow.svg")
        self.assertEqual(site_source("ja", "index.html"), ROOT / "site" / "index.html")

    def test_archive_names_follow_the_workspace_version(self):
        self.assertEqual(archive_name("1.2.3", "ja"), "ai1stmd-1.2.3.zip")
        self.assertEqual(archive_name("1.2.3", "en"), "ai1stmd-1.2.3-en.zip")
        with self.assertRaises(ValueError):
            archive_name("1.2.3", "fr")

    def test_workspace_version_must_be_unique(self):
        metadata = {
            "workspace_members": ["a", "b"],
            "packages": [{"id": "a", "version": "2.0.0"},
                         {"id": "b", "version": "2.0.0"},
                         {"id": "dependency", "version": "9.9.9"}],
        }
        self.assertEqual(workspace_version(metadata), "2.0.0")
        metadata["packages"][1]["version"] = "2.0.1"
        with self.assertRaises(ValueError):
            workspace_version(metadata)

    def test_language_shells_contain_localized_startup_guidance(self):
        for language, html in {
            "ja": '<html lang="ja"><p id="error" hidden>ビューアを起動できませんでした。原文</p></html>',
            "en": '<html lang="en"><p id="error" hidden>The viewer could not start. Open the source.</p></html>',
        }.items():
            with self.subTest(language=language):
                check_shell_language({"site/index.html": html.encode()}, language)
        with self.assertRaises(ValueError):
            check_shell_language({"site/index.html": b'<html lang="ja">no guidance</html>'}, "ja")

    def test_startup_scripts_do_not_hardcode_translations(self):
        for name in ("bootstrap.js", "fallback.js"):
            text = (ROOT / "site" / "viewer" / name).read_text(encoding="utf-8")
            self.assertFalse(any("\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff"
                                 for ch in text), name)
            self.assertNotIn("The viewer could not start", text, name)

    def test_language_shells_share_one_structure(self):
        shells = {}
        for language in LANGUAGES:
            html = site_source(language, "index.html").read_text(encoding="utf-8")
            shells[language] = html
            self.assertIn(f'lang="{language}"', html, language)
        ids = {language: sorted(re.findall(r'\bid="([^"]+)"', html))
               for language, html in shells.items()}
        self.assertEqual(ids["ja"], ids["en"])
        self.assertIn("raw-link", ids["ja"])
        self.assertIn("documents", ids["ja"])
        for language, html in shells.items():
            self.assertRegex(html, r'<nav id="documents"[^>]*\bhidden\b', language)
            self.assertRegex(html, r'<nav id="documents"[^>]*\baria-label="[^"]+"', language)
        scripts = {language: re.findall(r'src="([^"]+)"', html)
                   for language, html in shells.items()}
        self.assertEqual(scripts["ja"], scripts["en"])

    def test_language_checker_expectations_match_the_shipped_files(self):
        checker = load_language_checker()
        self.assertEqual(set(checker.EXPECTED), set(LANGUAGES))
        strings = (ROOT / "crates" / "viewer" / "src" / "i18n.rs").read_text(encoding="utf-8")
        for language, expected in checker.EXPECTED.items():
            with self.subTest(language=language):
                html = site_source(language, "index.html").read_text(encoding="utf-8")
                for key in ("rendered", "raw", "llms", "documents"):
                    self.assertIn(expected[key], html, key)
                self.assertIn(f'"{expected["documents"]}"', strings, "documents")
                self.assertIn(expected["startup"], html, "startup")
                self.assertIn(f'"{expected["source_file"]}"', strings, "source_file")
                self.assertIn('HTTP {status}', strings, "http_status")
                self.assertTrue(expected["missing"].endswith("HTTP 404）")
                                or expected["missing"].endswith("HTTP 404)"),
                                expected["missing"])
        self.assertNotEqual(checker.EXPECTED["ja"]["missing"], checker.EXPECTED["en"]["missing"])
        self.assertNotEqual(checker.EXPECTED["ja"]["startup"], checker.EXPECTED["en"]["startup"])

    def test_english_demo_contains_no_japanese_text(self):
        for name in SITE:
            path = site_source("en", name)
            if path.suffix not in {".md", ".html", ".txt", ".svg"}:
                continue
            text = path.read_text(encoding="utf-8")
            self.assertEqual(cjk_characters(text), [], name)
        readme = (ROOT / "docs" / "demo-en" / "README.md").read_text(encoding="utf-8")
        self.assertEqual(cjk_characters(readme), [], "docs/demo-en/README.md")

    def test_viewer_logic_has_no_literal_translations(self):
        source = (ROOT / "crates" / "viewer" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertEqual(cjk_characters(source), [], "crates/viewer/src/lib.rs")
        self.assertTrue("language_from_attr" in source)
        self.assertTrue('get_attribute("lang")' in source)

    def test_internal_link_checker_accepts_valid_and_rejects_missing_links(self):
        files = {
            "site/index.md": (
                "[ok](./docs/a.md)\n"
                "![fig](./assets/flow.svg)\n"
                "[external](https://example.com/)\n"
                "[outside](../../outside.md)\n"
                "```\n[example](./missing.md)\n```\n"
            ).encode(),
            "site/docs/a.md": b"[home](../index.md) [missing-fragment](../index.md#x)\n",
            "site/assets/flow.svg": b"<svg/>",
        }
        check_internal_links(files)
        check_internal_links({**files, "site/viewer/ai1stmd_bg.wasm": b"\0asm\1\0\0\0\xa9"})
        check_internal_links({**files, "THIRD-PARTY-NOTICES.txt": b"see [x](./nope.md)\n"})
        for broken in (
            {**files, "site/index.md": b"[missing](./nope.md)\n"},
            {**files, "site/docs/a.md": b"[missing](../nope.md)\n"},
            {"site/index.html": b'<a href="./nope.html">x</a>'},
        ):
            with self.subTest(paths=list(broken)), self.assertRaises(ValueError):
                check_internal_links(broken)

    def bundled_text(self, language):
        files = {name: (ROOT / name).read_bytes() for name in docs_for(language)}
        for name in SITE:
            files["site/" + name] = site_source(language, name).read_bytes()
        return files

    def test_llms_index_and_page_references_are_checked_in_both_languages(self):
        for language in LANGUAGES:
            with self.subTest(language=language):
                files = self.bundled_text(language)
                check_internal_links(files)

                index = "site/llms.txt"
                broken = {**files, index: files[index] + b"\n[Broken](./docs/missing.md)\n"}
                with self.assertRaises(ValueError) as caught:
                    check_internal_links(broken)
                message = str(caught.exception)
                self.assertIn(index, message)
                self.assertIn("docs/missing.md", message)

                shell = "site/index.html"
                missing = files[shell].replace(
                    b"</main>", b'<a href="?page=docs/missing.md">Missing</a></main>')
                with self.assertRaises(ValueError) as caught:
                    check_internal_links({**files, shell: missing})
                message = str(caught.exception)
                self.assertIn(shell, message)
                self.assertIn("?page=docs/missing.md", message)

                existing = files[shell].replace(
                    b"</main>", b'<a href="?page=docs/guide.md">Guide</a></main>')
                check_internal_links({**files, shell: existing})

                for rejected in (b"?page=../AGENTS.md", b"?page=/etc/passwd",
                                 b"?page=", b"?page=a.md&page=b.md", b"?page=..%2Fx.md"):
                    with self.subTest(language=language, target=rejected):
                        html = files[shell].replace(
                            b"</main>", b'<a href="' + rejected + b'">Bad</a></main>')
                        with self.assertRaises(ValueError):
                            check_internal_links({**files, shell: html})

                ignored = files[shell].replace(
                    b"</main>",
                    b'<a href="#top">Top</a><a href="?view=raw">Raw</a>'
                    b'<a href="https://example.com/x.md">Out</a></main>')
                check_internal_links({**files, shell: ignored})

    def test_shell_page_references_resolve_from_the_deployment_base(self):
        """R1: `index.html?page=` uses the shell directory, not the shell name."""
        shell = "site/index.html"
        accepted = {
            "?page=docs/guide.md": "site/docs/guide.md",
            "index.html?page=docs/guide.md": "site/docs/guide.md",
            "./?page=docs/guide.md": "site/docs/guide.md",
            "/?page=docs/guide.md": "site/docs/guide.md",
            "?%70age=docs/guide.md": "site/docs/guide.md",
        }
        rejected = {
            "?page=docs%2Fguide.md": "encoded-separator",
            "?page=style.css": "not-markdown",
            "?page=../AGENTS.md": "dot-segment",
            "?page=": "empty-value",
            "?page=a.md&page=b.md": "duplicate",
            "?page=..%2Fx.md": "encoded-separator",
            "docs/guide.md?page=index.md": "non-shell",
        }
        for language in LANGUAGES:
            with self.subTest(language=language):
                files = self.bundled_text(language)
                for href, required in accepted.items():
                    self.assertEqual(referenced_path(shell, href), required, href)
                    html = files[shell].replace(
                        b"</main>", b'<a href="' + href.encode() + b'">Ok</a></main>')
                    check_internal_links({**files, shell: html})
                for href, reason in rejected.items():
                    with self.subTest(language=language, target=href):
                        html = files[shell].replace(
                            b"</main>", b'<a href="' + href.encode() + b'">Bad</a></main>')
                        with self.assertRaises(ValueError) as caught:
                            check_internal_links({**files, shell: html})
                        message = str(caught.exception)
                        self.assertIn(shell, message)
                        self.assertIn(href, message)
                        if reason != "non-shell":
                            self.assertIn(reason, message)
                missing = files[shell].replace(
                    b"</main>", b'<a href="?page=docs/missing.md">Missing</a></main>')
                with self.assertRaises(ValueError) as caught:
                    check_internal_links({**files, shell: missing})
                self.assertIn("site/docs/missing.md", str(caught.exception))

    def test_page_values_follow_the_same_rules_as_the_viewer(self):
        """The shared fixture is the contract between page.rs and this checker."""
        cases = (ROOT / "tests" / "page_cases.txt").read_text(encoding="utf-8")
        checked = 0
        for number, line in enumerate(cases.splitlines(), start=1):
            if not line.strip() or line.startswith("#"):
                continue
            fields = line.split("\t")
            self.assertEqual(len(fields), 3, f"line {number}: {line!r}")
            verdict, value, expected = fields
            query = "page=" + value
            if verdict == "allow":
                self.assertEqual(page_parameter(query), expected, line)
            else:
                with self.assertRaises(PageValueError, msg=line) as caught:
                    page_parameter(query)
                self.assertEqual(caught.exception.reason, expected, line)
                with self.assertRaises(ValueError):
                    referenced_path("site/index.html", "?" + query)
            checked += 1
        self.assertGreaterEqual(checked, 30)
        # The page values from the re-audit table stay in the shared fixture;
        # its fourth case is an href, covered by the test above.
        for value in ("docs/guide.md", "docs%2Fguide.md", "style.css"):
            self.assertIn(value, cases)

    def test_japanese_document_names_resolve_in_both_languages(self):
        """Phase 4B: the checker accepts the same Japanese names as the viewer."""
        shell = "site/index.html"
        document = "site/docs/使い方.md"
        body = (
            "# 使い方\n\n"
            "[ガイド](./guide.md)\n"
            "![図](../assets/flow.svg)\n"
        ).encode()
        for language in LANGUAGES:
            with self.subTest(language=language):
                files = {**self.bundled_text(language), document: body}
                check_internal_links(files)
                for href in ("?page=docs/使い方.md",
                             "?page=docs/%E4%BD%BF%E3%81%84%E6%96%B9.md",
                             "index.html?page=docs/使い方.md"):
                    self.assertEqual(referenced_path(shell, href), "site/docs/使い方.md", href)
                    html = files[shell].replace(
                        b"</main>", b'<a href="' + href.encode() + b'">x</a></main>')
                    check_internal_links({**files, shell: html})
                with self.assertRaises(ValueError) as caught:
                    check_internal_links({**files, document: body + "[欠落](./欠落.md)\n".encode()})
                self.assertIn("site/docs/欠落.md", str(caught.exception))
                for href in ("?page=docs%2F使い方.md", "?page=docs/使い方",
                             "?page=../使い方.md", "?page=docs/が.md"):
                    with self.subTest(language=language, target=href):
                        html = files[shell].replace(
                            b"</main>", b'<a href="' + href.encode() + b'">x</a></main>')
                        with self.assertRaises(ValueError):
                            check_internal_links({**files, shell: html})

    def test_language_checker_japanese_cases_match_the_page_rules(self):
        """The browser scenarios use names the checker accepts or rejects as marked."""
        checker = load_language_checker()
        self.assertEqual(checker.JAPANESE_DOC, "docs/使い方.md")
        self.assertEqual(page_document(checker.JAPANESE_DOC), checker.JAPANESE_DOC)
        self.assertEqual(page_document(checker.ENCODED_DOC), checker.JAPANESE_DOC)
        self.assertNotEqual(checker.JAPANESE_DOC, checker.ENCODED_DOC)
        # One reason per rejected value, in the order check_language.py lists them.
        expected = ("invalid-utf8", "encoded-separator", "encoded-residual-percent",
                    "invalid-segment", "control-character", "invalid-segment",
                    "dot-segment")
        self.assertEqual(len(checker.REJECTED_JAPANESE), len(expected))
        reasons = []
        for value in checker.REJECTED_JAPANESE:
            with self.assertRaises(PageValueError, msg=value) as caught:
                page_document(value)
            reasons.append(caught.exception.reason)
        self.assertEqual(reasons, list(expected))

    def test_shipped_index_lists_every_document_for_the_navigation(self):
        """The viewer builds its list from this heading and these links."""
        for language in LANGUAGES:
            with self.subTest(language=language):
                text = site_source(language, "llms.txt").read_text(encoding="utf-8")
                self.assertIn("\n## Documents\n", text)
                section = text.split("\n## Documents\n", 1)[1].split("\n## ", 1)[0]
                links = re.findall(r"\[([^\]]+)\]\(([^)]+)\)", section)
                self.assertEqual(
                    [target for _, target in links],
                    ["./index.md", "./docs/overview.md", "./docs/guide.md",
                     "./docs/next.md"])
                for title, target in links:
                    value = target[2:] if target.startswith("./") else target
                    self.assertEqual(page_document(value), value, title)

    def test_language_checker_uses_each_index_own_labels(self):
        """R1: the labels are per language, so the check must not share them."""
        checker = load_language_checker()
        self.assertEqual(len(checker.DOCUMENTS_TARGETS), 4)
        for language in LANGUAGES:
            with self.subTest(language=language):
                text = site_source(language, "llms.txt").read_text(encoding="utf-8")
                section = text.split("\n## Documents\n", 1)[1].split("\n## ", 1)[0]
                links = re.findall(r"\[([^\]]+)\]\(([^)]+)\)", section)
                self.assertEqual([title for title, _ in links],
                                 list(checker.EXPECTED[language]["documents_items"]))
                self.assertEqual(
                    [target[2:] if target.startswith("./") else target
                     for _, target in links],
                    list(checker.DOCUMENTS_TARGETS))
        self.assertNotEqual(checker.EXPECTED["ja"]["documents_items"],
                            checker.EXPECTED["en"]["documents_items"])

    def test_browser_harnesses_share_the_index_expectations(self):
        """R1: a second hardcoded list is what let the two archives drift."""
        browser = ROOT / "tests" / "browser"
        sys.path.insert(0, str(browser))
        try:
            import run_tests
        finally:
            sys.path.remove(str(browser))
        checker = load_language_checker()
        self.assertEqual(list(run_tests.DOCUMENTS_TARGETS), list(checker.DOCUMENTS_TARGETS))
        self.assertEqual(list(run_tests.LANGUAGE_EXPECTED["ja"]["documents_items"]),
                         list(checker.EXPECTED["ja"]["documents_items"]))
        source = (browser / "run_tests.py").read_text(encoding="utf-8")
        self.assertNotIn('"Home", "Overview", "Guide", "Next"', source)

    def test_language_shells_reserve_the_contents_region(self):
        """Phase 4D: the empty region is filled and labelled per language."""
        checker = load_language_checker()
        labels = {}
        for language in LANGUAGES:
            with self.subTest(language=language):
                html = site_source(language, "index.html").read_text(encoding="utf-8")
                nav = re.search(r'<nav id="toc"[^>]*>', html)
                self.assertIsNotNone(nav, language)
                self.assertRegex(nav.group(0), r"\bhidden\b")
                label = re.search(r'aria-label="([^"]+)"', nav.group(0))
                self.assertIsNotNone(label, language)
                self.assertEqual(label.group(1), checker.EXPECTED[language]["toc"])
                labels[language] = label.group(1)
        self.assertNotEqual(labels["ja"], labels["en"])

    def test_language_checker_contents_match_the_shipped_guides(self):
        """Phase 4D: each archive's list is read from its own guide."""
        checker = load_language_checker()
        strings = (ROOT / "crates" / "viewer" / "src" / "i18n.rs").read_text(encoding="utf-8")
        for language in LANGUAGES:
            with self.subTest(language=language):
                expected = checker.EXPECTED[language]
                guide = site_source(language, "docs/guide.md").read_text(encoding="utf-8")
                self.assertEqual(tuple(heading_labels(guide)),
                                 tuple(expected["toc_items"]))
                self.assertGreaterEqual(len(expected["toc_items"]), 1)
                for key in ("toc", "heading_link"):
                    self.assertIn('"%s"' % expected[key], strings, key)
        for key in ("toc", "heading_link"):
            self.assertNotEqual(checker.EXPECTED["ja"][key],
                                checker.EXPECTED["en"][key], key)
        # The index has more levels than the guide, so both levels are covered.
        index = site_source("ja", "index.md").read_text(encoding="utf-8")
        self.assertEqual(
            heading_labels(index),
            ["仕組み", "表示確認用の要素", "コード", "画像", "生HTMLの扱い",
             "複数ページ", "原文と目次"])

    def test_browser_harnesses_read_the_contents_expectations(self):
        """Phase 4D: a second copy of the labels is what let 4C's lists drift."""
        browser = ROOT / "tests" / "browser"
        sys.path.insert(0, str(browser))
        try:
            import run_tests
        finally:
            sys.path.remove(str(browser))
        checker = load_language_checker()
        self.assertEqual(tuple(run_tests.TOC_LABELS),
                         tuple(checker.EXPECTED["ja"]["toc_items"]))
        self.assertEqual(run_tests.TOC_LABELS[run_tests.LONG_TABLE], "長い表")
        # check_language.py owns the labels; the other harness must read them.
        source = (browser / "run_tests.py").read_text(encoding="utf-8")
        self.assertNotIn('"相対リンク", "画像", "長い表", "長いコード", "原文と目次"',
                         source)
        self.assertNotIn("この見出しへのリンク", source)
        language = (browser / "check_language.py").read_text(encoding="utf-8")
        self.assertIn("check_contents(browser, session, expected, args.lang, base, requests)",
                      language)
        anchors = (browser / "run_tests.py").read_text(encoding="utf-8")
        self.assertIn("        check_review(session, browser)\n"
                      "        check_anchors(session, browser)\n"
                      "        check_failures(session, browser)\n", anchors)
        for key in ('"toc"', '"headings"', '"hash"'):
            self.assertIn(key, anchors, key)
            self.assertIn(key, language, key)

    def test_private_paths_are_detected_and_rejected(self):
        for name in ("AGENTS.md", "PLAN.md", "DESIGN.md", "PHASE4A_REVIEW.md",
                     "translations.json", "target/x", "docs/crate.rs", "Cargo.lock"):
            self.assertTrue(is_private_path(name), name)
        for name in ("SECURITY.md", "README.md", "site/index.html",
                     "THIRD-PARTY-NOTICES.txt"):
            self.assertFalse(is_private_path(name), name)
        with self.assertRaises(ValueError):
            check_private_paths({"AGENTS.md": b"private"})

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


class BrowserHarnessTests(unittest.TestCase):
    """Phase 4D R2/R3: the harnesses must judge positions and waits correctly."""

    def test_language_checker_snapshot_measures_scroll_geometry(self):
        """R2: the position check needs the viewport and the document height."""
        checker = load_language_checker()
        for field in ("viewportHeight: innerHeight",
                      "scrollY: Math.round(window.scrollY)",
                      "documentHeight: document.documentElement.scrollHeight"):
            self.assertIn(field, checker.SNAPSHOT, field)

    def test_language_checker_splits_the_request_log_at_the_click(self):
        """R2: the initial GET must not be counted as the jump's own traffic."""
        checker = load_language_checker()
        source = inspect.getsource(checker.check_contents)
        clears = [position for position in range(len(source))
                  if source.startswith('requests.write_bytes(b"")', position)]
        self.assertGreaterEqual(len(clears), 2)
        visit = source.index("visit(browser")
        click = source.index("link.click()")
        self.assertLess(clears[0], visit)
        self.assertTrue(any(visit < position < click for position in clears[1:]))
        for label in ("表示", "言語別の見出し", "見出しの記載順", "目次と見出しIDが一致",
                      "見出しリンクの表示名", "初回表示で本文を取得", "移動先のURL",
                      "移動先の位置", "現在の項目", "同一文書内の移動で再取得しない"):
            self.assertIn(label, source, label)
        self.assertNotIn("abs(", source)
        self.assertIn("reached(moved", source)

    def test_reached_accepts_a_visible_tail_at_the_bottom(self):
        """R2: the English guide's last heading stops at 370px, not 40px."""
        checker = load_language_checker()
        long_document = {"headings": [{"id": "h-x", "top": 40}],
                         "viewportHeight": 813, "scrollY": 1200, "documentHeight": 2400}
        self.assertTrue(checker.at_top(long_document, "h-x"))
        self.assertTrue(checker.reached(long_document, "h-x"))
        tail = {"headings": [{"id": "h-x", "top": 370}],
                "viewportHeight": 813, "scrollY": 392, "documentHeight": 1205}
        self.assertFalse(checker.at_top(tail, "h-x"))
        self.assertTrue(checker.reached(tail, "h-x"))
        above = {"headings": [{"id": "h-x", "top": -100}],
                 "viewportHeight": 813, "scrollY": 392, "documentHeight": 1205}
        self.assertFalse(checker.reached(above, "h-x"))
        middle = {"headings": [{"id": "h-x", "top": 300}],
                  "viewportHeight": 813, "scrollY": 200, "documentHeight": 4000}
        self.assertFalse(checker.reached(middle, "h-x"))
        missing = {"headings": [], "viewportHeight": 813, "scrollY": 0,
                   "documentHeight": 1205}
        self.assertFalse(checker.reached(missing, "h-x"))

    def test_english_guide_ends_with_the_only_contents_entry(self):
        """R2: the checked entry is the last section, so the tail is short."""
        checker = load_language_checker()
        guide = site_source("en", "docs/guide.md").read_text(encoding="utf-8")
        self.assertEqual(heading_labels(guide), ["Add a page"])
        self.assertEqual(tuple(checker.EXPECTED["en"]["toc_items"]), ("Add a page",))

    def test_language_checker_reads_document_gets_from_the_log(self):
        checker = load_language_checker()
        with tempfile.TemporaryDirectory() as work:
            log = Path(work) / "requests.log"
            log.write_text("GET /index.html\nGET /docs/guide.md\n"
                           "GET /llms.txt\nDONE /docs/guide.md\n"
                           "GET /project/docs/使い方.md\n", encoding="utf-8")
            self.assertEqual(checker.document_requests(log),
                             ["/docs/guide.md", "/project/docs/使い方.md"])

    def test_run_tests_keeps_the_raw_external_href_and_rejects_injected_attributes(self):
        run_tests = load_run_tests()
        source = inspect.getsource(run_tests.check_link_attributes)
        self.assertIn("getAttribute(\"href\")", source)
        self.assertIn('"#document [onmouseover]"', source)
        self.assertIn('"#document script"', source)
        self.assertIn("HOSTILE_LINK", inspect.getsource(run_tests.main))

    def test_run_tests_judges_the_contents_by_fragment_not_by_heading_index(self):
        """R3: the list has no level 1 title, so its indexes are one lower."""
        run_tests = load_run_tests()
        toc = {"items": [{"fragment": "#h-a", "current": None},
                         {"fragment": "#h-b", "current": "location"},
                         {"fragment": "#h-c", "current": None}]}
        self.assertEqual(run_tests.toc_index(toc, "h-a"), 0)
        self.assertEqual(run_tests.toc_index(toc, "h-c"), 2)
        self.assertIsNone(run_tests.toc_index(toc, "h-unknown"))
        self.assertIsNone(run_tests.toc_index(None, "h-a"))
        self.assertEqual(run_tests.current_flags(toc), [None, "location", None])
        self.assertEqual(run_tests.current_flags(None), [])
        # A missing entry must read as "not current", never raise: the run has
        # to finish and record a FAIL, not die with a KeyError.
        self.assertEqual(run_tests.current_at(toc, "h-b"), "location")
        self.assertIsNone(run_tests.current_at(toc, "h-unknown"))
        self.assertIsNone(run_tests.current_at(None, "h-b"))
        self.assertEqual(run_tests.expected_flags(toc, "h-b"), [None, "location", None])
        self.assertEqual(run_tests.expected_flags(toc, "h-c"), [None, None, "location"])
        self.assertIsNone(run_tests.expected_flags(toc, "h-unknown"))
        self.assertEqual(run_tests.LONG_TABLE, 2)
        self.assertEqual(run_tests.TOC_LABELS[run_tests.LONG_TABLE], "長い表")

    def test_run_tests_pins_its_own_viewport_and_keeps_ids_apart(self):
        """R3: the phone width leaked into check_anchors, and doc ids crossed."""
        run_tests = load_run_tests()
        source = inspect.getsource(run_tests.check_anchors)
        self.assertIn('"width": 1024', source)
        self.assertIn('"width": 375', source)
        self.assertIn('"Emulation.clearDeviceMetricsOverride"', source)
        self.assertLess(source.index('"width": 1024'), source.index('"width": 375'))
        self.assertIn('guide_ids = [heading["id"] for heading in headings]', source)
        self.assertIn('doc_ids = [heading["id"] for heading in snap["headings"]]', source)
        self.assertIn('[同じ節](#" + doc_ids[1]', source)
        self.assertIn('./guide.md#" + guide_ids[1]', source)
        self.assertIn("wait_heading(session, browser, guide_url", source)
        self.assertIn("wait_location(session, browser, guide_url", source)
        for label in ("広い画面で始まる", "文書名付きの同一文書は再取得しない",
                      "別文書は文書だけ取得", "別文書の見出しへ移動", "戻るで元の文書",
                      "キーボード: 目次から移動", "モバイル幅: 目次から移動"):
            self.assertIn(label, source, label)

    def test_run_tests_reaches_headings_with_the_short_tail_rule(self):
        run_tests = load_run_tests()
        tail = {"headings": [{"id": "h-x", "top": 370}],
                "viewportHeight": 813, "scrollY": 392, "documentHeight": 1205}
        self.assertFalse(run_tests.at_top(tail, "h-x"))
        self.assertTrue(run_tests.reached(tail, "h-x"))
        middle = {"headings": [{"id": "h-x", "top": 300}],
                  "viewportHeight": 813, "scrollY": 200, "documentHeight": 4000}
        self.assertFalse(run_tests.reached(middle, "h-x"))

    def test_viewer_repeats_the_jump_after_images_settle(self):
        """R4: the first jump is repeated when an image settles the layout.

        The viewer may not wait for images, and it may not fetch the Markdown
        again; the correction only repeats the jump it already made.
        """
        viewer = (ROOT / "crates" / "viewer" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("fn watch_images", viewer)
        self.assertIn('for event in ["load", "error"]', viewer)
        self.assertIn("fn realign", viewer)
        self.assertIn("scroll_to_anchor(&self.document, &anchor)", viewer)
        for name in ("fn correct", "fn realign"):
            body = viewer.split(name, 1)[1].split("\n    }\n", 1)[0]
            self.assertNotIn("fetch", body, name)
        manifest = (ROOT / "crates" / "viewer" / "Cargo.toml").read_text(encoding="utf-8")
        for feature in ("AddEventListenerOptions", "DomRect", "HtmlImageElement",
                        "KeyboardEvent", "NodeList"):
            self.assertIn('"%s"' % feature, manifest, feature)

    def test_viewer_never_takes_the_position_back(self):
        """R4: a reader who scrolls keeps the page, and the listeners are passive."""
        viewer = (ROOT / "crates" / "viewer" / "src" / "lib.rs").read_text(encoding="utf-8")
        # Passive listeners can never delay or cancel the reader's own scroll.
        self.assertIn("fn passive_listener", viewer)
        self.assertIn("set_passive(true)", viewer)
        for event in ('"wheel"', '"touchstart"', '"touchmove"', '"scroll"'):
            self.assertIn(event, viewer)
        self.assertIn("fn notice_scroll", viewer)
        # The reader, the source view and a URL without a heading all release it.
        self.assertIn("raw_follow.stop()", viewer)
        self.assertIn("None => follow.stop()", viewer)
        self.assertIn("state.anchor = None;", viewer)
        # A late layout change is corrected; a reader's scroll is not.
        self.assertIn("fn scroll_action", viewer)
        self.assertIn("ScrollAction::Accept", viewer)
        self.assertIn("ScrollAction::Realign", viewer)
        self.assertIn("ScrollAction::Release", viewer)
        self.assertIn("fn scroll_moved", viewer)
        self.assertIn("fn target_moved", viewer)

    def test_slow_image_regression_waits_for_the_settled_layout(self):
        """R4: the delayed image is a fixture, and the check is the jump rule."""
        server = (ROOT / "tests" / "browser" / "server.py").read_text(encoding="utf-8")
        self.assertIn('"/slowimg/assets/flow.svg"', server)
        run_tests = load_run_tests()
        source = inspect.getsource(run_tests.check_slow_images)
        for label in ("遅延画像: 直リンクは本文を待たせない",
                      "遅延画像: 画像は本文の後に読み込む",
                      "遅延画像: 画像の分だけ本文が伸びる",
                      "遅延画像: 読み込み後の見出し位置",
                      "遅延画像: 文書取得は1回",
                      "遅延画像: 操作時点では画像は未読み込み",
                      "遅延画像: スクロール後に戻さない",
                      "遅延画像: ホイール時点では画像は未読み込み",
                      "遅延画像: ホイールは上へ動く",
                      "遅延画像: ホイールの位置を保つ"):
            self.assertIn(label, source, label)
        # The position is judged by the shared jump rule, not a wider tolerance.
        self.assertIn("reached(settled, target)", source)
        self.assertNotIn("tolerance=", source)
        # The window load event waits for images, so the drawn state is checked
        # on its own; waiting for the load event would hide the pending image.
        self.assertIn("def navigate_drawn", inspect.getsource(run_tests))
        self.assertIn("navigate_drawn(session, browser", source)
        self.assertIn("pending[\"complete\"] is False", source)
        self.assertIn('settled["documentHeight"] > early["documentHeight"]', source)
        main = inspect.getsource(run_tests.main)
        self.assertIn('Path(ROOT) / "slowimg"', main)
        self.assertIn("check_slow_images(session, browser)", main)

    def test_programmatic_scroll_starts_from_the_painted_heading(self):
        """CI: a scroll driven before the first jump was painted went back.

        `navigate_drawn` stops at the drawn dataset, which can be a frame ahead
        of the placement: the browser's own fragment navigation still had to
        run. The scroll made then looked like the page placing the heading, so
        the viewer kept following and took the position back once the image
        settled. The scroll has to start from a heading that has held still on
        screen, and it has to reach zero at once.
        """
        run_tests = load_run_tests()
        source = inspect.getsource(run_tests.check_slow_images)
        block = source.split("# --- a programmatic scroll", 1)[1]
        block = block.split("# --- a wheel gesture", 1)[0]
        scroll = block.split("record(", 1)[0]
        self.assertIn("pending = image_state(session, browser)", scroll)
        self.assertIn("painted = wait_painted_heading(session, browser, target)", scroll)
        self.assertIn('pending["complete"] is False', block)
        self.assertIn("immediate = scroll_to_top(session, browser)", scroll)
        # One move, once: a failed scroll is recorded, never retried.
        self.assertEqual(scroll.count("scroll_to_top"), 1)
        self.assertEqual(scroll.count("wait_painted_heading"), 1)
        # The image is still pending while the scroll is made, not after it.
        self.assertLess(scroll.index("pending = image_state"), scroll.index("scroll_to_top"))
        self.assertLess(scroll.index("wait_painted_heading"), scroll.index("scroll_to_top"))
        # The checks stay as strict as before: zero at once, zero after, and
        # the position the reader left untouched.
        for condition in ("painted is not None and placed[\"scrollY\"] > 0 and",
                          "immediate == 0 and scrolled == 0",
                          'after["scrollY"] == scrolled',
                          'after["documentHeight"] > placed["documentHeight"]'):
            self.assertIn(condition, block, condition)
        self.assertNotIn("tolerance=", source)
        # The wheel starts from the same painted frame, so its own placement
        # cannot be mistaken for the gesture.
        wheel = source.split("# --- a wheel gesture", 1)[1]
        self.assertIn("painted = wait_painted_heading(session, browser, target)",
                      wheel.split("Input.synthesizeScrollGesture", 1)[0])
        self.assertIn('pending["complete"] is False', wheel.split("record(", 1)[1])
        after_wheel = source.split("Input.synthesizeScrollGesture", 1)[1]
        self.assertIn("painted is not None and placed > 0 and at_bottom", after_wheel)
        # The wait is measured over animation frames and gives up by itself.
        self.assertIn("requestAnimationFrame", run_tests.PAINTED_HEADING)
        self.assertIn("performance.now() + limit", run_tests.PAINTED_HEADING)
        self.assertIn("resolve(null)", run_tests.PAINTED_HEADING)
        self.assertNotIn("setTimeout(sample", run_tests.PAINTED_HEADING)
        stub = StubBrowser(None)
        self.assertIsNone(run_tests.wait_painted_heading(None, stub, "h-x", timeout=0.05))
        self.assertIn('"h-x"', stub.expressions[0])
        self.assertIn("requestAnimationFrame", stub.expressions[0])
        painted = {"top": 16, "scrollY": 1090, "frames": 3}
        answered = StubBrowser(painted)
        self.assertEqual(run_tests.wait_painted_heading(None, answered, "h-x", timeout=0.05),
                         painted)
        # The move and the read share one task, so a pending placement cannot
        # cancel the scroll after the test has already moved on.
        self.assertIn("window.scrollTo(0, 0)", run_tests.SCROLL_TO_TOP)
        self.assertIn("Math.round(window.scrollY)", run_tests.SCROLL_TO_TOP)
        read = StubBrowser(0)
        self.assertEqual(run_tests.scroll_to_top(None, read), 0)

    def test_wheel_regression_moves_up_from_the_bottom(self):
        """R5: the wheel gesture has to go up, and still not be taken back.

        The shared heading sits at the bottom of the page, so a gesture that
        keeps heading down cannot change the position and cannot show whether
        the page was held. The check also proves the reader moved before the
        image settled and that the settled layout left the position alone.
        """
        run_tests = load_run_tests()
        source = inspect.getsource(run_tests.check_slow_images)
        gesture = source.split("synthesizeScrollGesture", 1)[1].split("}", 1)[0]
        self.assertIn('"yDistance": 400', gesture)
        self.assertNotIn("-400", gesture)
        self.assertIn('"gestureSourceType": "mouse"', gesture)
        # Upward movement, the bottom start and the held position are all
        # required; the tolerance for the jump itself is not widened.
        self.assertIn("at_bottom", source)
        self.assertIn("wheeled < placed", source)
        self.assertIn("held == wheeled", source)
        self.assertIn("bottom[\"documentHeight\"]", source)
        self.assertIn("after[\"documentHeight\"] > bottom[\"documentHeight\"]", source)
        self.assertNotIn("tolerance=", source)
        # The gesture is made while the delayed image is still pending, so a
        # later correction would be visible as a moved position.
        wheel = source.split("# --- a wheel gesture", 1)[1].split("record(", 1)[0]
        self.assertIn("pending = image_state(session, browser)", wheel)
        self.assertIn('pending["complete"] is False', source)

    def test_broken_image_keeps_the_article_usable(self):
        """R4: a failed image must not break the page or the jump."""
        run_tests = load_run_tests()
        source = inspect.getsource(run_tests.check_broken_image)
        for label in ("画像失敗: 本文は使える", "画像失敗: 画像の読み込みを終える",
                      "画像失敗: 例外を出さない", "画像失敗: 見出しへ移動",
                      "画像失敗: 文書取得は1回"):
            self.assertIn(label, source, label)
        self.assertIn("Runtime.exceptionThrown", source)
        self.assertIn("reached(settled, target)", source)
        self.assertIn('loaded=False', source)
        main = inspect.getsource(run_tests.main)
        self.assertIn("check_broken_image(session, browser)", main)

    def test_browser_waits_report_their_own_timeouts(self):
        """R3: a poll that times out must fail the check, not pass silently."""
        run_tests = load_run_tests()
        browser = ROOT / "tests" / "browser"
        sys.path.insert(0, str(browser))
        try:
            import cdp
        finally:
            sys.path.remove(str(browser))
        url = "http://127.0.0.1:1/?page=docs/guide.md#h-x"
        stuck = StubBrowser(False)
        self.assertFalse(run_tests.wait_location(None, stuck, url, timeout=0.05))
        self.assertIn('location.href === new URL(', stuck.expressions[0])
        self.assertIn('dataset.viewer === "ready"', stuck.expressions[0])
        unready = StubBrowser(False)
        run_tests.wait_location(None, unready, url, ready=False, timeout=0.05)
        self.assertNotIn('dataset.viewer === "ready"', unready.expressions[0])
        answered = StubBrowser(True)
        self.assertTrue(run_tests.wait_location(None, answered, url, timeout=0.05))
        heading = StubBrowser(False)
        self.assertFalse(run_tests.wait_heading(None, heading, url, "h-x", timeout=0.05))
        self.assertIn('document.getElementById("h-x") !== null', heading.expressions[0])
        erroring = StubBrowser(cdp.CDPError())
        self.assertFalse(run_tests.wait_until(None, erroring, "true", timeout=0.05))


if __name__ == "__main__":
    unittest.main()
