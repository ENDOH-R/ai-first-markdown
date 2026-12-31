# AI1stMD user and developer guide

[README](../README.md) · [日本語](guide.ja.md)

## Local preview

1. Extract the ZIP into an empty folder. From that folder run `python3 -m http.server 8000 --bind 127.0.0.1 --directory site` and open [the local demo](http://127.0.0.1:8000/). The ZIP includes the viewer. Opening HTML via `file://` is unsupported.
2. Edit `site/index.md`, add Markdown under `site/docs/` and update `site/llms.txt`. Refresh to see changes. No build is needed.
3. Publish only the **contents of `site/`** at the root or a subdirectory. Everything there is public. Keep drafts and secrets elsewhere. Apply the MIME and security-header rules in `site/_headers` using your host’s configuration, adjusting paths for subdirectories; see the hosting notes below. Serve WASM as `application/wasm` and Markdown as `text/markdown; charset=utf-8`. Avoid redirects for documents.
4. Keep the two licenses and `THIRD-PARTY-NOTICES.txt` with redistributed copies.

The viewer needs JavaScript and WebAssembly. If the startup script does not begin within 8 seconds, or WASM initialization does not finish within 15 seconds, the viewer shows a hint pointing to the original Markdown and `llms.txt`. Initialization that completes after the deadline does not replace that hint or fetch the document. Markdown files and the index are directly readable without JavaScript.

## Add a document

Create `site/docs/notes.md` and add `[Notes](./docs/notes.md)` to `site/index.md`. The viewer opens it at `?page=docs/notes.md`. Add the direct link `[Notes](./docs/notes.md)` to `site/llms.txt` for AI clients. To include an image from `site/assets/photo.jpg` in your notes, use `![Photo description](../assets/photo.jpg)`.

## Hosting settings and verification

Publish the **contents of the extracted `site/` directory**, never the repository root or the ZIP itself. Keep `index.html`, the Markdown files, `llms.txt`, assets, and `viewer/` together. The shell uses relative URLs and treats the directory containing `index.html` as the deployment base, so it works at a host root or under a path such as `/project/`. Do not rewrite `?page=...` URLs to HTML.

### Standard web hosting

Configure your host to serve Markdown as `text/markdown; charset=utf-8`, the index as `text/plain; charset=utf-8`, and WASM as `application/wasm`. Also apply the security headers from `site/_headers` if the host allows custom response headers. Check that `index.md` and `docs/guide.md` return the original text directly under your site URL.

### GitHub Pages

- Publish the extracted `site/` contents. With GitHub Actions, upload that directory as the Pages artifact (for example, `actions/upload-pages-artifact` with `path: site`) and deploy it with `actions/deploy-pages`. When publishing from a branch, put the contents at the root of the publishing branch or in its `/docs` directory; do not point Pages at the repository root. Add an empty `.nojekyll` file to the published tree for branch publishing so Markdown is not processed as a Jekyll page.
- A project site is served under `https://<owner>.github.io/<repo>/`; a user or organization site is served at `https://<owner>.github.io/`. Both bases are supported. A custom domain changes the hostname, not the viewer's relative-path rules.
- GitHub Pages ignores `_headers` and controls MIME and response headers itself. The `.md` URLs must return the original Markdown bytes, not an HTML-rendered page. Confirm the actual `Content-Type` values; if this host cannot provide the required types or the security headers, use a host or proxy that allows header configuration.
- Verify `https://<owner>.github.io/<repo>/`, `.../?page=docs/guide.md`, `.../index.md`, `.../llms.txt`, and `.../viewer/ai1stmd_bg.wasm`. For a root site, omit `/<repo>`. Check the Markdown URLs with `curl -sSI` and reject redirects to `.html`.

### Cloudflare Pages

- Connect the repository with an empty build command and `site` as the output directory, or use Direct Upload with the contents of the extracted `site/` directory. `index.html` must be at the deployment root, not inside an extra `site/` level.
- Production is normally served at `https://<project>.pages.dev/` or at the root of a custom domain. The viewer also supports a subdirectory base, but Cloudflare Pages does not provide that base by itself; if a proxy mounts the files at `/project/`, keep the tree together and retest all URLs.
- Cloudflare Pages reads `_headers` from the deployment root. Its absolute path patterns must be adjusted if the site is mounted under a subpath. The bundled file sets MIME types plus `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, `X-Frame-Options`, and a `frame-ancestors` CSP. Cloudflare may set or normalize `Content-Type` from the file extension, so verify the deployed response rather than assuming that a header override was accepted.
- Verify `https://<project>.pages.dev/`, `.../?page=docs/guide.md`, `.../index.md`, `.../llms.txt`, and `.../viewer/ai1stmd_bg.wasm`. Use `curl -sSI` to confirm `text/markdown; charset=utf-8`, `text/plain; charset=utf-8`, and `application/wasm`, and confirm that the Markdown responses are not redirects or rendered HTML.

## Build a distribution from the repository

With Python 3.9+, Rust, the WASM target and matching wasm-bindgen CLI (see below), run `python3 -B scripts/package.py`. It builds fresh bindings, writes `dist/ai1stmd-<version>.zip`, verifies a clean extraction, rejects unsafe archive names, and checks that the ZIP is reproducible byte-for-byte. Add `--browser` on macOS with Chrome and curl to test the extracted files. CI runs these checks, uploads the verified ZIP as a workflow artifact, and runs a separate Cargo audit with pinned action revisions and tool versions; it does not publish a release. The remaining build and test commands require a source checkout.

## Repository layout

| Path | Role |
| --- | --- |
| `crates/core` | UTF-8/BOM handling, Markdown parsing, URL policy (no browser dependencies) |
| `crates/viewer` | wasm-bindgen viewer; builds the DOM with `createElement`/`textContent` |
| `site/` | Static shell, sample document, styles and startup scripts — the only publish target |

Pages are selected with `?page=docs/guide.md`; relative links and images resolve against the displayed document and stay inside the deployment base. Invalid `page` values are rejected before any document request. Themes and search are planned for later phases.

## Tests

```sh
cargo test
cargo fmt --all --check
cargo clippy --workspace --all-targets -- -D warnings
python3 -B -m unittest discover -s tests
```

The Python distribution tests cover an empty-directory extraction, unsafe and duplicate archive entries, byte-for-byte reproducibility, the public file list and third-party license notices. They need no browser or network.

## Build the viewer and serve the site

Built WASM is not committed. Build it before serving `site/`.

```sh
rustup target add wasm32-unknown-unknown
cargo install wasm-bindgen-cli --version 0.2.131   # must match wasm-bindgen in Cargo.lock
cargo build -p ai1stmd-viewer --release --target wasm32-unknown-unknown
wasm-bindgen target/wasm32-unknown-unknown/release/ai1stmd.wasm \
  --target web --no-typescript --out-dir site/viewer --out-name ai1stmd
python3 -m http.server -d site 8000 --bind 127.0.0.1
```

Open [the viewer](http://127.0.0.1:8000/), [a nested page](http://127.0.0.1:8000/?page=docs/guide.md), [the source](http://127.0.0.1:8000/index.md) and [llms.txt](http://127.0.0.1:8000/llms.txt). The simple Python server does not send `charset=utf-8`; when deploying, apply the MIME and security headers documented in `site/_headers`.

The source link points to the requested Markdown file once the viewer validates its path, even if loading fails. Before validation, including when JavaScript is disabled, the link is labeled トップの原文 and opens `index.md`.

Run `python3 -B tests/browser/run_tests.py` from the repository root on macOS with Google Chrome installed. It serves temporary copies of `site/` on `127.0.0.1:18741` and uses a temporary Chrome profile. The suite includes a 10-second delayed initialization that must still succeed and an initialization that replies after the 15-second deadline, which must keep the guidance visible and fetch no Markdown.

Limits: documents up to 1 MiB and nesting up to 64 levels. Page paths and local references are ASCII; local query strings and fragments are not supported in the MVP. Raw HTML is displayed as text. External images and links using schemes other than `http`/`https` are not rendered as images or links.

## Security

Report vulnerabilities as described in [SECURITY.md](https://github.com/ENDOH-R/ai-first-markdown/blob/main/SECURITY.md). Never place drafts, credentials, or other secrets in `site/`, because every file there may be served directly.

## License

Choose either [MIT](../LICENSE-MIT) or [Apache-2.0](../LICENSE-APACHE). Third-party components retain their own licenses.
