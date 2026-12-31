"""Build a local distribution and test only its extracted contents."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TARGET = "wasm32-unknown-unknown"
# Deliberately exclude drafts, local configuration and stale generated files.
SITE = (
    "_headers", "index.html", "index.md", "style.css", "llms.txt",
    "docs/guide.md", "docs/next.md", "docs/overview.md", "assets/flow.svg",
    "viewer/bootstrap.js", "viewer/fallback.js",
)
DOCS = ("README.md", "README.ja.md", "SECURITY.md", "LICENSE-APACHE", "LICENSE-MIT")
BINDINGS = ("ai1stmd.js", "ai1stmd_bg.wasm")
LICENSE_PREFIXES = ("LICENSE", "LICENCE", "COPYING", "COPYRIGHT", "NOTICE", "UNLICENSE")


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


def build(work):
    metadata = json.loads(subprocess.check_output([
        "cargo", "metadata", "--locked", "--format-version=1", "--filter-platform", TARGET
    ], cwd=ROOT))
    packages = {p["name"]: p["version"] for p in metadata["packages"]}
    expected = "wasm-bindgen " + packages["wasm-bindgen"]
    check_bindgen_version(expected)
    subprocess.run(["cargo", "build", "--locked", "--release", "--target", TARGET,
                    "-p", "ai1stmd-viewer"], cwd=ROOT, check=True)
    wasm = Path(metadata["target_directory"]) / TARGET / "release/ai1stmd.wasm"
    subprocess.run(["wasm-bindgen", str(wasm), "--target", "web", "--no-typescript",
                    "--out-dir", str(work), "--out-name", "ai1stmd"], check=True)
    files = {}
    archive_names = [*DOCS, *("site/" + path for path in SITE),
                     *("site/viewer/" + path for path in BINDINGS)]
    if len(archive_names) != len(set(archive_names)):
        raise ValueError("Duplicate distribution path")
    for name in archive_names:
        validate_entry_name(name)
    for name in (*DOCS, *("site/" + path for path in SITE)):
        path = ROOT / name
        if path.resolve() != path:
            raise ValueError(f"Unexpected symlink: {name}")
        files[name] = path.read_bytes()
    for name in BINDINGS:
        files["site/viewer/" + name] = (work / name).read_bytes()
    files["THIRD-PARTY-NOTICES.txt"] = notices(metadata)
    return f"ai1stmd-{packages['ai1stmd-viewer']}.zip", files


def verify(archive, files, destination):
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
    return site


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true", help="run Chrome on the extracted site")
    args = parser.parse_args()
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dist) as tmp:
        work = Path(tmp)
        name, files = build(work)
        archive = work / name
        archive.write_bytes(archive_bytes(files))
        verify_deterministic(archive, files)
        site = verify(archive, files, work / "extracted")
        if args.browser:
            subprocess.run([sys.executable, "-B", str(ROOT / "tests/browser/run_tests.py"),
                            "--site", str(site)], check=True)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        archive.replace(dist / name)
        print(f"Verified {len(files)} files in dist/{name}\nSHA-256 {digest}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(f"error: {error}")
