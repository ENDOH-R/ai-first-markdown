"""Build reproducible Japanese and English distributions from one checkout."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import posixpath
import re
import stat
import string
import unicodedata
import subprocess
import sys
import tempfile
import zipfile
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
TARGET = "wasm32-unknown-unknown"

# Files shared by both languages. Language-specific pages live in site/ (ja)
# and docs/demo-en/ (en); packaging combines them without copying a demo build.
SHARED_SITE = ("_headers", "style.css", "viewer/bootstrap.js", "viewer/fallback.js")
PAGE_SITE = (
    "index.html", "index.md", "llms.txt", "docs/guide.md", "docs/next.md",
    "docs/overview.md", "assets/flow.svg",
)
SITE = (*SHARED_SITE, *PAGE_SITE)
LANGUAGES = ("ja", "en")
DOCS_COMMON = ("SECURITY.md", "LICENSE-APACHE", "LICENSE-MIT")
DOCS_JA = ("README.md", "README.ja.md", *DOCS_COMMON)
DOCS_EN = ("README.md", *DOCS_COMMON)
DOCS = DOCS_JA
BINDINGS = ("ai1stmd.js", "ai1stmd_bg.wasm")
LICENSE_PREFIXES = ("LICENSE", "LICENCE", "COPYING", "COPYRIGHT", "NOTICE", "UNLICENSE")
PRIVATE_NAMES = {"AGENTS.md", "PLAN.md", "DESIGN.md", "translations.json"}
PRIVATE_PARTS = {".git", "target", "dist", "node_modules", "__pycache__"}

SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
FENCED_CODE = re.compile(r"```.*?```", re.S)
MD_LINK = re.compile(r"!?\[[^\]]*\]\(([^)\n]+)\)")
HTML_ATTR = re.compile(r'\b(?:href|src)="([^"]+)"')

# The shell CSP and the HTTP header policy are kept here in one place. The
# meta policy cannot carry `frame-ancestors`, so the `_headers` policy is the
# same list with that directive appended. `'wasm-unsafe-eval'` is the only
# eval-like allowance the viewer needs.
META_CSP = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; "
    "style-src 'self'; img-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'none'"
)
HEADERS_CSP = META_CSP + "; frame-ancestors 'none'"

# Security headers every response under `/*` must carry, and the content types
# that path-specific rules must keep declaring. Both lists are matched against
# complete `_headers` blocks, so a header cannot be moved under another path.
ROOT_SECURITY_HEADERS = (
    "X-Content-Type-Options: nosniff",
    "Referrer-Policy: strict-origin-when-cross-origin",
    "Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "X-Frame-Options: DENY",
)
SITE_CONTENT_TYPES = (
    "Content-Type: text/markdown; charset=utf-8",
    "Content-Type: application/wasm",
)


def validate_entry_name(name):
    """Reject archive names that could escape the extraction directory."""
    if not name or name.startswith("/") or "\\" in name:
        raise ValueError(f"Unsafe ZIP entry: {name!r}")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in name):
        raise ValueError(f"Unsafe ZIP entry: {name!r}")
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"Unsafe ZIP entry: {name!r}")


def archive_bytes(files):
    """Build a deterministic ZIP archive from an in-memory file map."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name in sorted(files):
            validate_entry_name(name)
            data = files[name]
            if not data:
                raise ValueError(f"Empty file: {name}")
            entry = zipfile.ZipInfo(name)
            entry.external_attr = 0o100644 << 16
            bundle.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def verify_deterministic(archive, files):
    """Require the archive to match a second build from the same files."""
    if archive.read_bytes() != archive_bytes(files):
        raise ValueError("ZIP archive is not reproducible")


def archive_name(version, language):
    """Archive name from the workspace version; English adds an -en suffix."""
    if language not in LANGUAGES:
        raise ValueError(f"Unknown language: {language!r}")
    suffix = "" if language == "ja" else "-en"
    return f"ai1stmd-{version}{suffix}.zip"


def docs_for(language):
    return DOCS_JA if language == "ja" else DOCS_EN


def site_source(language, name):
    """Return the source path for a site file in the requested language."""
    if name not in SITE:
        raise ValueError(f"Unknown site file: {name!r}")
    if language not in LANGUAGES:
        raise ValueError(f"Unknown language: {language!r}")
    if name in SHARED_SITE:
        return ROOT / "site" / name
    root = ROOT / "site" if language == "ja" else ROOT / "docs" / "demo-en"
    return root / name


def distribution_paths(language):
    return [*docs_for(language), *("site/" + name for name in SITE),
            *("site/viewer/" + name for name in BINDINGS),
            "THIRD-PARTY-NOTICES.txt"]


def is_private_path(name):
    """Whether a path belongs to local notes, sources or build output."""
    parts = name.split("/")
    base = parts[-1]
    if base in PRIVATE_NAMES:
        return True
    if base.startswith("PHASE") and base.endswith("_REVIEW.md"):
        return True
    if any(part in PRIVATE_PARTS for part in parts):
        return True
    return name.endswith((".rs", ".toml", ".lock", ".py", ".profraw", ".profdata"))


def check_private_paths(files):
    found = sorted(name for name in files if is_private_path(name))
    if found:
        raise ValueError(f"Private path in distribution: {found}")


def local_link_targets(name, data):
    """Links declared by a text source; binaries such as the WASM are skipped.

    Markdown files and every `llms.txt` index are scanned for Markdown links so a
    broken AI index cannot slip through. HTML shells expose their references
    through `href`/`src` attributes, which also covers `?page=` links.
    """
    is_index = name.rsplit("/", 1)[-1] == "llms.txt"
    if not (name.endswith((".md", ".html")) or is_index):
        return []
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"Invalid UTF-8 in {name}: {error}") from error
    if name.endswith(".html"):
        return HTML_ATTR.findall(text)
    return MD_LINK.findall(FENCED_CODE.sub("", text))


PAGE_PARAM = "page"

# Japanese letters a file name may contain, matching segment.rs in crates/core:
# hiragana, katakana, the long vowel mark and Han ideographs. Combining marks
# (U+3099, U+309A) and kana punctuation such as U+30FB stay outside the set.
JAPANESE_RANGES = (
    (0x3041, 0x3096),   # ひらがな
    (0x309D, 0x309F),   # ひらがなの繰り返し記号
    (0x30A1, 0x30FA),   # カタカナ
    (0x30FC, 0x30FF),   # 長音符とカタカナの繰り返し記号
    (0x3400, 0x4DBF),   # 漢字（CJK拡張A）
    (0x4E00, 0x9FFF),   # 漢字（CJK統合漢字）
)


def is_japanese_letter(char):
    """Whether `char` is a Japanese letter allowed in a file name."""
    code = ord(char)
    return any(low <= code <= high for low, high in JAPANESE_RANGES)


SEGMENT_START = frozenset(
    string.ascii_letters + string.digits + "-_")
SEGMENT_CONTINUE = SEGMENT_START | {"."}


class PageValueError(ValueError):
    """A `?page=` value the viewer rejects, with a stable reason token.

    The token is the lower-case `PageError` variant name from
    crates/core/src/page.rs. tests/page_cases.txt lists the allowed and denied
    values once, and both implementations check that same file, so a rule can
    never drift between the checker and the viewer.
    """

    def __init__(self, reason, value):
        super().__init__(f"rejected page value {value!r} ({reason})")
        self.reason = reason
        self.value = value


def hex_digit(data, index):
    """Value of one hex digit at `index`, or `None` when it is not hex."""
    if index >= len(data):
        return None
    byte = data[index]
    if 0x30 <= byte <= 0x39:
        return byte - 0x30
    if 0x61 <= byte <= 0x66:
        return byte - 0x61 + 10
    if 0x41 <= byte <= 0x46:
        return byte - 0x41 + 10
    return None


def decode_page_segment(raw):
    """Decode one path segment exactly once, as `decode_segment` does.

    UTF-8 names arrive either percent-encoded or as literal characters, so bytes
    above 0x7F are kept and the whole segment must then decode as UTF-8. Nothing
    is normalized: the name always refers to the bytes the server holds.
    """
    try:
        data = raw.encode("utf-8")
    except UnicodeEncodeError:
        raise PageValueError("invalid-utf8", raw) from None
    decoded = bytearray()
    index = 0
    while index < len(data):
        byte = data[index]
        if byte == ord("%"):
            high = hex_digit(data, index + 1)
            low = hex_digit(data, index + 2)
            if high is None or low is None:
                raise PageValueError("invalid-percent", raw)
            value = (high << 4) | low
            if value in (ord("/"), ord("\\")):
                raise PageValueError("encoded-separator", raw)
            if value == ord("%"):
                raise PageValueError("encoded-residual-percent", raw)
            if value <= 0x1F or value == 0x7F:
                raise PageValueError("control-character", raw)
            decoded.append(value)
            index += 3
        elif byte == ord("\\"):
            raise PageValueError("backslash", raw)
        elif byte <= 0x1F or byte == 0x7F:
            raise PageValueError("control-character", raw)
        else:
            decoded.append(byte)
            index += 1
    try:
        text = decoded.decode("utf-8")
    except UnicodeDecodeError:
        raise PageValueError("invalid-utf8", raw) from None
    if any(unicodedata.category(char) == "Cc" for char in text):
        raise PageValueError("control-character", raw)
    return text


def validate_page_segment(segment, raw):
    """Reject segments outside the character set (`validate_segment`)."""
    if not segment:
        raise PageValueError("empty-segment", raw)
    if segment in (".", ".."):
        raise PageValueError("dot-segment", raw)
    if not is_segment_start(segment[0]):
        raise PageValueError("invalid-segment", raw)
    if any(not is_segment_continue(char) for char in segment[1:]):
        raise PageValueError("invalid-segment", raw)


def is_segment_start(char):
    """ASCII letters, digits, `-`, `_` or a Japanese letter."""
    return char in SEGMENT_START or is_japanese_letter(char)


def is_segment_continue(char):
    return char in SEGMENT_CONTINUE or is_japanese_letter(char)


def page_document(value):
    """Canonical document path for a raw `page` value (`DocumentPath::parse`)."""
    if not value:
        raise PageValueError("empty-value", value)
    segments = []
    for part in value.split("/"):
        segment = decode_page_segment(part)
        validate_page_segment(segment, value)
        segments.append(segment)
    if not segments[-1].endswith(".md"):
        raise PageValueError("not-markdown", value)
    return "/".join(segments)


def decode_query_name(raw):
    """Leniently decode a parameter name; `None` when an escape is invalid."""
    data = raw.encode("utf-8")
    decoded = bytearray()
    index = 0
    while index < len(data):
        if data[index] == ord("%"):
            high = hex_digit(data, index + 1)
            low = hex_digit(data, index + 2)
            if high is None or low is None:
                return None
            decoded.append((high << 4) | low)
            index += 3
        else:
            decoded.append(data[index])
            index += 1
    return decoded.decode("utf-8", "replace")


def page_parameter(query):
    """Document named by a raw query string, `None` when it has no `page`.

    The raw value is validated segment by segment before it is decoded once, so
    `?page=docs%2Fguide.md` stays a rejected encoded separator instead of
    silently becoming a directory link, and `?page=style.css` cannot request a
    non-document. Raises `PageValueError` for anything the viewer rejects.
    """
    query = query[1:] if query.startswith("?") else query
    found = None
    for pair in query.split("&"):
        if not pair:
            continue
        name, separator, value = pair.partition("=")
        if decode_query_name(name) != PAGE_PARAM:
            continue
        if found is not None:
            raise PageValueError("duplicate", pair)
        if not separator or not value:
            raise PageValueError("empty-value", pair)
        found = value
    return None if found is None else page_document(found)


def resolve_shell_base(name, path, target):
    """Archive directory a `?page=` reference is resolved against.

    The viewer resolves page values against the shell's deployment base, so a
    page query only applies to the shell itself: an empty or directory URL, or
    a path naming an `index.html`. The base is that shell's directory; joining
    the value to the shell file name produced `site/index.html/docs/guide.md`.
    """
    raw = urllib.parse.unquote(path.split("#", 1)[0])
    if raw.startswith("/"):
        trimmed = raw.lstrip("/")
        resolved = posixpath.normpath(posixpath.join("site", trimmed or "."))
        directory = not trimmed or trimmed.endswith("/")
    else:
        resolved = posixpath.normpath(
            posixpath.join(posixpath.dirname(name), raw or ".")
        )
        directory = not raw or raw.endswith("/") or raw in (".", "..")
    if not directory:
        if posixpath.basename(resolved) != "index.html":
            raise ValueError(f"page query on a non-shell reference {target!r}")
        resolved = posixpath.dirname(resolved)
    return "" if resolved == "." else resolved


def referenced_path(name, target):
    """Archive path one local reference requires, or `None` if none applies.

    Raises `ValueError` for references the viewer would reject, so a shell cannot
    point at a document outside the deployment base.
    """
    path, _, query = target.partition("?")
    if query:
        try:
            page = page_parameter(query)
        except PageValueError as error:
            raise ValueError(f"invalid page reference {target!r}: {error}") from None
        if page is not None:
            base = resolve_shell_base(name, path, target)
            required = posixpath.normpath(posixpath.join(base, page))
            if required != "site" and not required.startswith("site/"):
                raise ValueError(f"page reference outside the deployment base {target!r}")
            return required
    if not path:
        # A bare query such as "?view=raw" names no packaged file.
        return None
    path = urllib.parse.unquote(path.split("#", 1)[0])
    if path.startswith("/"):
        return posixpath.normpath(posixpath.join("site", path.lstrip("/")))
    if path.endswith("/"):
        path += "index.html"
    required = posixpath.normpath(posixpath.join(posixpath.dirname(name), path))
    if name.startswith("site/") and not required.startswith("site/"):
        # Links that leave the deployment base are intentionally shown as text
        # by the viewer, so they are not archive requirements.
        return None
    if required in ("", ".", "..") or required.startswith("../"):
        return None
    return required


def check_internal_links(files):
    """Verify that bundled links, page references and assets resolve in the ZIP."""
    errors = []
    for name, data in files.items():
        for raw in local_link_targets(name, data):
            target = raw.strip().split()[0] if raw.strip() else ""
            if not target or target.startswith("#"):
                continue
            if target.startswith("//") or SCHEME.match(target):
                continue
            try:
                required = referenced_path(name, target)
            except ValueError as error:
                errors.append(f"{name}: {error}")
                continue
            if required is not None and required not in files:
                errors.append(f"{name}: missing link target {raw!r} -> {required}")
    if errors:
        raise ValueError("Broken internal links:\n" + "\n".join(errors))


def check_shell_language(files, language):
    html = files["site/index.html"].decode("utf-8")
    marker, startup = {
        "ja": ('lang="ja"', "ビューアを起動できませんでした"),
        "en": ('lang="en"', "The viewer could not start"),
    }[language]
    if marker not in html:
        raise ValueError(f"site/index.html is not marked as {language}")
    if startup not in html:
        raise ValueError(f"site/index.html lacks the {language} startup guidance")


CSP_META_TAG = f'<meta http-equiv="Content-Security-Policy" content="{META_CSP}">'
SHELL_HEAD = (
    "<!doctype html>",
    '<html lang="{language}">',
    "<head>",
    '<meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width,initial-scale=1">',
    CSP_META_TAG,
)


def check_shell_csp(html, name):
    """Require the fixed shell header, varying only the document language.

    Hosts that ignore `_headers` (GitHub Pages, for example) rely on this meta
    element, so its line must match exactly and the policy token must appear
    only once: a second copy hidden in a comment or `<template>` would make
    the policy ambiguous.
    """
    lines = tuple(html.splitlines())
    accepted = tuple(
        tuple(line.replace("{language}", language) for line in SHELL_HEAD)
        for language in LANGUAGES
    )
    if lines[:len(SHELL_HEAD)] not in accepted:
        raise ValueError(
            f"{name} does not start with the fixed shell header and meta Content-Security-Policy")
    if html.lower().count("content-security-policy") != 1:
        raise ValueError(f"{name} must contain exactly one meta Content-Security-Policy")


def security_header_blocks(text):
    """Split `_headers` text into (rule, indented headers) blocks.

    A rule owns the indented lines that follow it. An indented line before any
    rule, or a rule written indented under another rule, cannot apply where it
    looks like it does, so parsing the file this way keeps a header bound to
    the path that actually governs it. Rules must also begin with `/`, which
    keeps a header that lost its indentation from being read as a path.
    """
    blocks = []
    current = None
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if raw[0].isspace():
            if current is None:
                raise ValueError(
                    f"site/_headers line {number} has a header before any rule")
            current[1].append(line)
        else:
            if not line.startswith("/"):
                raise ValueError(
                    f"site/_headers line {number} is not a path rule: {line!r}")
            current = (line, [])
            blocks.append(current)
    return blocks


def check_security_headers(text):
    """Require the complete HTTP CSP on `/*` and the fixed declarations.

    The header line must stay indented beneath the `/*` rule: moving it under
    another path, or indenting `/*` itself, silently narrows or drops the
    policy, so both cases are rejected here.
    """
    blocks = security_header_blocks(text)
    roots = [headers for rule, headers in blocks if rule == "/*"]
    if len(roots) != 1:
        raise ValueError("site/_headers must contain exactly one '/*' rule")
    headers = roots[0]
    for line in ROOT_SECURITY_HEADERS:
        if headers.count(line) != 1:
            raise ValueError(
                f"site/_headers '/*' rule must declare {line!r} exactly once")
    expected = f"Content-Security-Policy: {HEADERS_CSP}"
    policies = [line for line in headers
                if line.lower().startswith("content-security-policy:")]
    if policies != [expected]:
        raise ValueError(
            f"site/_headers '/*' rule must declare exactly {expected!r}")
    elsewhere = [line for rule, lines in blocks if rule != "/*" for line in lines
                 if line.lower().startswith("content-security-policy:")]
    if elsewhere:
        raise ValueError(
            "site/_headers declares Content-Security-Policy outside the '/*' rule")
    declared = [line for _, lines in blocks for line in lines]
    for line in SITE_CONTENT_TYPES:
        if line not in declared:
            raise ValueError(f"site/_headers lacks {line!r}")


def validate_shell_sources():
    """Check both language shells in the checkout, not just the requested one."""
    for language in LANGUAGES:
        path = site_source(language, "index.html")
        check_shell_csp(path.read_text(encoding="utf-8"), str(path.relative_to(ROOT)))


def validate_distribution(files, language):
    check_private_paths(files)
    expected = set(distribution_paths(language))
    if set(files) != expected:
        missing = sorted(expected - set(files))
        extra = sorted(set(files) - expected)
        raise ValueError(f"Unexpected distribution contents: missing={missing} extra={extra}")
    if language not in LANGUAGES:
        raise ValueError(f"Unknown language: {language!r}")
    check_shell_language(files, language)
    check_shell_csp(
        files["site/index.html"].decode("utf-8"), f"site/index.html ({language})"
    )
    check_security_headers(files["site/_headers"].decode("utf-8"))
    check_internal_links(files)


def license_files(pkg, directory):
    paths = []
    explicit = pkg.get("license_file")
    explicit_path = None
    if explicit:
        explicit_path = Path(explicit)
        if not explicit_path.is_absolute():
            explicit_path = directory / explicit_path
        if explicit_path.is_file():
            paths.append(explicit_path)
        else:
            explicit_path = None
    for path in sorted(directory.iterdir()):
        if path.is_file() and path.name.startswith(LICENSE_PREFIXES) and path not in paths:
            paths.append(path)
    return paths, explicit_path


def notices(metadata):
    sections = ["Third-party notices for the WASM build (including build dependencies)"]
    for pkg in sorted(metadata["packages"], key=lambda p: p["id"]):
        if pkg["id"] in metadata["workspace_members"]:
            continue
        name = pkg["name"]
        directory = Path(pkg["manifest_path"]).parent
        files, explicit = license_files(pkg, directory)
        has_license_text = explicit is not None or any(
            path.name.startswith(("LICENSE", "LICENCE", "COPYING", "UNLICENSE"))
            for path in files
        )
        if not has_license_text:
            raise ValueError(f"Missing third-party license for {name}")
        license = pkg.get("license") or "see license file"
        sections.append(f"=== {name} {pkg['version']} ({license}) ===")
        for file in files:
            text = file.read_text(encoding="utf-8").strip()
            if not text:
                raise ValueError(f"Empty notice: {file}")
            sections.append(f"{file.name}\n{text}")
    return ("\n\n".join(sections) + "\n").encode()


def check_bindgen_version(expected):
    try:
        actual = subprocess.check_output(
            ["wasm-bindgen", "--version"], text=True, stderr=subprocess.STDOUT
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        actual = ""
    if actual != expected:
        found = f" (found {actual})" if actual else ""
        raise RuntimeError(f"Install {expected} to match Cargo.lock{found}")


def workspace_version(metadata):
    members = set(metadata["workspace_members"])
    versions = {pkg["version"] for pkg in metadata["packages"] if pkg["id"] in members}
    if len(versions) != 1:
        raise ValueError(f"Expected one workspace version, found {sorted(versions)}")
    return versions.pop()


def build_bindings(work, metadata):
    packages = {p["name"]: p["version"] for p in metadata["packages"]}
    expected = "wasm-bindgen " + packages["wasm-bindgen"]
    check_bindgen_version(expected)
    subprocess.run(["cargo", "build", "--locked", "--release", "--target", TARGET,
                    "-p", "ai1stmd-viewer"], cwd=ROOT, check=True)
    wasm = Path(metadata["target_directory"]) / TARGET / "release/ai1stmd.wasm"
    subprocess.run(["wasm-bindgen", str(wasm), "--target", "web", "--no-typescript",
                    "--out-dir", str(work), "--out-name", "ai1stmd"], check=True)


def distribution_files(metadata, work, version, language):
    files = {}
    for name in docs_for(language):
        path = ROOT / name
        if path.resolve() != path:
            raise ValueError(f"Unexpected symlink: {name}")
        files[name] = path.read_bytes()
    for name in SITE:
        path = site_source(language, name)
        if path.resolve() != path:
            raise ValueError(f"Unexpected symlink: {name}")
        files["site/" + name] = path.read_bytes()
    for name in BINDINGS:
        files["site/viewer/" + name] = (work / name).read_bytes()
    files["THIRD-PARTY-NOTICES.txt"] = notices(metadata)
    validate_distribution(files, language)
    return files


def verify(archive, files, destination, language=None):
    destination.mkdir()
    with zipfile.ZipFile(archive) as bundle:
        infos = bundle.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate ZIP entry")
        for info in infos:
            validate_entry_name(info.filename)
            if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError(f"Unexpected ZIP entry: {info.filename}")
        if sorted(names) != sorted(files):
            raise ValueError("Unexpected ZIP contents")
        bad = bundle.testzip()
        if bad is not None:
            raise ValueError(f"Corrupt ZIP entry: {bad}")
        bundle.extractall(destination)
    for name, data in files.items():
        if not data or (destination / name).read_bytes() != data:
            raise ValueError(f"Empty or changed file: {name}")
    site = destination / "site"
    if not (site / "viewer/ai1stmd_bg.wasm").read_bytes().startswith(b"\0asm\1\0\0\0"):
        raise ValueError("Invalid WASM header")
    if language is not None:
        if language not in LANGUAGES:
            raise ValueError(f"Unknown language: {language!r}")
        html = (site / "index.html").read_text(encoding="utf-8")
        marker, startup = {
            "ja": ('lang="ja"', "ビューアを起動できませんでした"),
            "en": ('lang="en"', "The viewer could not start"),
        }[language]
        if marker not in html or startup not in html:
            raise ValueError(f"Extracted site is not the {language} shell")
    return site


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lang", choices=(*LANGUAGES, "all"), default="ja",
                        help="build one language or both (default: ja)")
    parser.add_argument("--browser", action="store_true", help="run Chrome on extracted sites")
    args = parser.parse_args()
    languages = LANGUAGES if args.lang == "all" else (args.lang,)
    validate_shell_sources()
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dist) as tmp:
        work = Path(tmp)
        metadata = json.loads(subprocess.check_output([
            "cargo", "metadata", "--locked", "--format-version=1", "--filter-platform", TARGET
        ], cwd=ROOT))
        version = workspace_version(metadata)
        build_bindings(work, metadata)
        sites = {}
        for language in languages:
            name = archive_name(version, language)
            files = distribution_files(metadata, work, version, language)
            archive = work / name
            archive.write_bytes(archive_bytes(files))
            verify_deterministic(archive, files)
            sites[language] = verify(archive, files, work / ("extracted-" + language), language)
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            archive.replace(dist / name)
            print(f"Verified {len(files)} files in dist/{name}\nSHA-256 {digest}")
        if args.browser:
            for language, site in sites.items():
                subprocess.run([sys.executable, "-B", str(ROOT / "tests/browser/check_language.py"),
                                "--site", str(site), "--lang", language], check=True)
            if "ja" in sites:
                subprocess.run([sys.executable, "-B", str(ROOT / "tests/browser/run_tests.py"),
                                "--site", str(sites["ja"])], check=True)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        script = next((Path(arg).name for arg in error.cmd if str(arg).endswith(".py")),
                      "command")
        raise SystemExit(f"error: {script} failed (exit {error.returncode})")
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(f"error: {error}")
