# AI1stMD user and developer guide

[README](../README.md) · [日本語](guide.ja.md)

## Local preview

1. Extract the ZIP into an empty folder. From that folder run `python3 -m http.server 8000 --bind 127.0.0.1 --directory site` and open [the local demo](http://127.0.0.1:8000/). The ZIP includes the viewer. Opening HTML via `file://` is unsupported.
2. Edit `site/index.md`, add Markdown under `site/docs/` and update `site/llms.txt`. Refresh to see changes. No build is needed.
3. Publish only the **contents of `site/`** at the root or a subdirectory. Everything there is public. Keep drafts and secrets elsewhere. Apply the MIME and security-header rules in `site/_headers` using your host’s configuration, adjusting paths for subdirectories; see the hosting notes below. Serve WASM as `application/wasm` and Markdown as `text/markdown; charset=utf-8`. Avoid redirects for documents.
4. Keep the two licenses and `THIRD-PARTY-NOTICES.txt` with redistributed copies.

The viewer needs JavaScript and WebAssembly. If the startup script does not begin within 8 seconds, or WASM initialization does not finish within 15 seconds, the viewer shows a hint pointing to the original Markdown and `llms.txt`. Initialization that completes after the deadline does not replace that hint or fetch the document. Markdown files and the index are directly readable without JavaScript.

## Search, themes and code copying

These features are available from v0.3.0.

- **Search** the titles and Markdown source of the first 50 listed documents, up to 5 MiB in total. Queries stay in your browser. Reload the page to search updated files.
- **Theme** defaults to Auto and follows your system appearance. Choose Light or Dark to keep a fixed theme. If your browser allows storage, other pages on the same origin remember your choice.
- **Copy** beside a rendered code block copies its text with indentation and line breaks. If your browser blocks clipboard access, press ⌘C or Ctrl+C to copy the selected code.

## Add a document

Create `site/docs/notes.md` and add `[Notes](./docs/notes.md)` to `site/index.md`. The viewer opens it at `?page=docs/notes.md`. Add the direct link `[Notes](./docs/notes.md)` to `site/llms.txt` for AI clients. To include an image from `site/assets/photo.jpg` in your notes, use `![Photo description](../assets/photo.jpg)`.

Links under `## Documents` in `site/llms.txt` become the document list in the viewer. Each visit fetches only `llms.txt`, beside the article, to build it. External URLs, absolute paths, non-Markdown targets, and links with a query or fragment are ignored, and a document missing from the list still opens through `?page=` or a link in the text. When `llms.txt` is absent, empty, malformed, or larger than 64 KiB the list stays hidden and the article and source view are unchanged. The open document is shown in bold and underlined, and on a phone the list folds behind its summary.

The list keeps the first 50 entries: a repeated target keeps its first entry, and later entries are not shown. A label longer than 120 characters is shortened with `…`. A document left out of the list still opens from `llms.txt`, from a direct `?page=...` link, or from a link in the text.

### Update a step in a product manual

Create two files in `site/docs/` for a fictional desk lamp manual.

- Start `操作手順.md` with `# Setup and switching on`. Leave a blank line and write “Press the round button to switch the lamp on.”
- Start `care.md` with `## Everyday care`. Leave a blank line and write “Wipe the lens with a dry, soft cloth in small circles.”

Add these two lines under the existing `## Documents` heading in `site/llms.txt`. You can write the Japanese filename as it appears on disk.

```markdown
- [Setup](./docs/操作手順.md)
- [Care](./docs/care.md)
```

Open **Setup** from the list and search for “in small circles”. Open **Care** from the results, click the `#` beside **Everyday care**, and share the URL from the address bar.

Replace “in small circles” with “in long even strokes” and upload just `docs/care.md`. Keep the heading text to preserve the shared URL. If the page is already open, reload it before searching for “long even strokes”. Follow the source link to check the updated Markdown.

## Use Obsidian-style document links

Starting with v0.4.0, you can keep Obsidian-style links when publishing your notes. The feature is off by default. To try it in the extracted ZIP, follow these steps.

1. In `site/index.html`, change the opening `<html lang="en">` to `<html lang="en" data-wikilinks="true">`. Keep `lang="ja"` if you use the Japanese edition.
2. Write `[[docs/guide|Read the guide]]` in `site/index.md` and reload the site. Select “Read the guide” to open `site/docs/guide.md`. The source view still shows the double brackets.
3. To turn the feature off, remove the `data-wikilinks` attribute and reload.

`[[docs/guide]]` and `[[docs/guide.md]]` open the same document. Without a label, the viewer displays the path inside the brackets. Ordinary Markdown links are relative to the current document. Double brackets always start at the root of your published `site/` folder, even on a nested page. Include the extension for a file at the root, as in `[[index.md]]`.

Japanese paths work too. For example, `[[docs/操作手順|Read the instructions]]` opens `site/docs/操作手順.md`. Use a single `|` followed by a nonempty label. For filenames containing a period, write the full filename, as in `[[docs/v1.2.md]]`.

The viewer never searches folders for a bare name like `[[guide]]`. Embeds such as `![[docs/guide]]`, heading fragments and external URLs are unsupported. Use standard Markdown links for headings and in `llms.txt`.

## Heading links and the in-page contents

The viewer gives every heading a fixed id derived from its text. The `#` link beside a heading puts a shareable URL for that heading in the address bar. A URL with a fragment looks like `?page=docs/guide.md#h-add-a-page` and opens scrolled to that heading. In the Markdown itself you can write `[Add a page](#h-add-a-page)` or `[Start of the next document](./next.md#h-deployment-checklist)`. Everything after `#` stays out of the fetch target, and an unknown id is ignored so the article still shows. A link that names the document you already have — `./index.md` or `./guide.md` before a heading fragment — also stays inside that document and does not reload it.

The id rules are:

- The prefix is `h-`. ASCII letters and digits are lower-cased, and a run of them is one segment (`Phase 4D` becomes `h-phase-4d`).
- Every other letter or digit — kana, Han, full-width forms — is spelled as `x` plus the lower-case hex code point (`仕組み` becomes `h-x4ed5-x7d44-x307f`).
- Punctuation, symbols and spaces separate segments, and a heading with no usable letter becomes `h-section`.
- Headings that would share an id get `-2`, `-3` and so on, in document order.

Level 2 and 3 headings also appear in the in-page contents list. It starts open on wide screens and folded at 600 px and below, and its summary toggles it. The contents list and the heading links work from the keyboard, and moving between headings never refetches the document. Back and forward return to the previous heading and to the top of the page.

Because ids come from the heading text, **renaming a heading, inserting another heading above it, or reordering duplicate headings changes what an older shared URL points to.** Keep the wording of headings you share widely. There is no syntax for choosing an id by hand. The contents list holds every level 2 and 3 heading, but a label is shortened with `…` after 120 characters.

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
- Cloudflare Pages reads `_headers` from the deployment root. Its absolute path patterns must be adjusted if the site is mounted under a subpath. The bundled file sets MIME types plus `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, `X-Frame-Options`, and a complete CSP containing `default-src 'self'`, `script-src 'self' 'wasm-unsafe-eval'`, and `frame-ancestors 'none'`. The HTML meta CSP uses the same allowlist and appears before any script in the head. On a host that ignores `_headers`, that meta element is the only effective policy, so packaging checks both. Cloudflare may set or normalize `Content-Type` from the file extension, so verify the deployed response rather than assuming that a header override was accepted.
- Verify `https://<project>.pages.dev/`, `.../?page=docs/guide.md`, `.../index.md`, `.../llms.txt`, and `.../viewer/ai1stmd_bg.wasm`. Use `curl -sSI` to confirm `text/markdown; charset=utf-8`, `text/plain; charset=utf-8`, and `application/wasm`, and confirm that the Markdown responses are not redirects or rendered HTML.

## Build a distribution from the repository

With Python 3.9+, Rust, the WASM target and matching wasm-bindgen CLI (see below), run `python3 -B scripts/package.py --lang all`. One checkout then produces both archives from the single workspace version in `Cargo.toml`: `dist/ai1stmd-<version>.zip` for Japanese and `dist/ai1stmd-<version>-en.zip` for English. Use `--lang ja` or `--lang en` to build only one of them.

Bindings are built once per run and reused. Japanese pages come from `site/`, English pages from `docs/demo-en/`, and `_headers`, `style.css` and the startup scripts are shared. For each language the script checks:

- the archive holds exactly the expected files: the README(s), `SECURITY.md`, both licenses, `THIRD-PARTY-NOTICES.txt`, and the `site/` tree including the generated WASM;
- no private note, `*.rs`, `*.toml`, `Cargo.lock`, `target/`, `dist/` or `translations.json` was packaged;
- every relative Markdown and HTML link or image resolves inside the archive (anything published elsewhere uses an absolute URL, so links to already released versions never break);
- `_headers` still lists the MIME types and security headers, and the shell's `lang` attribute and startup guidance match the language;
- extraction into an empty directory matches every file, CRCs are valid, and a second build is byte-identical.

Add `--browser` on macOS with Chrome and curl to run `tests/browser/check_language.py` for each language and `tests/browser/run_tests.py` for Japanese. Each language must boot standalone and is checked at both the deployment root and under `/project/`: the normal screen, a missing document (HTTP 404), a rejected `page` value and a failed startup must all report in that language and keep a working source link.

Both languages ship the same WASM binary. The viewer reads `document.documentElement.lang` and selects a message table compiled into `crates/viewer/src/i18n.rs`, so a missing translation is a compile error. Translating the viewer means editing that table and the shell HTML; packaging never rewrites Rust sources and never depends on the published demo. CI runs these checks, uploads both verified ZIPs as a workflow artifact, and runs a separate Cargo audit with pinned action revisions and tool versions; it does not publish a release. The remaining build and test commands require a source checkout.

## Repository layout

| Path | Role |
| --- | --- |
| `crates/core` | UTF-8/BOM handling, Markdown parsing, URL policy (no browser dependencies) |
| `crates/viewer` | wasm-bindgen viewer; builds the DOM with `createElement`/`textContent` |
| `site/` | Static shell, sample document, styles and startup scripts — the only publish target |

Pages are selected with `?page=docs/guide.md`; relative links and images resolve against the displayed document and stay inside the deployment base. Invalid `page` values are rejected before any document request.

## Tests

```sh
cargo test
cargo fmt --all --check
cargo clippy --workspace --all-targets -- -D warnings
python3 -B -m unittest discover -s tests
```

The Python distribution tests cover an empty-directory extraction, unsafe and duplicate archive entries, byte-for-byte reproducibility, the per-language file lists, archive naming, private-path rejection, internal links (including every `llms.txt` and shell `?page=` reference), shell language markers, third-party license notices, agreement between each shipped `llms.txt` and the visible document list, and agreement between `check_language.py` and the shipped shells. They need no browser or network.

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

Run `python3 -B tests/browser/run_tests.py` from the repository root on macOS with Google Chrome installed. It serves temporary copies of `site/` on `127.0.0.1:18741` and uses a temporary Chrome profile. To check one language of an extracted archive on its own, run `python3 -B tests/browser/check_language.py --site <site dir> --lang ja` (or `en`). The suite includes a 10-second delayed initialization that must still succeed and an initialization that replies after the 15-second deadline, which must keep the guidance visible and fetch no Markdown.

Limits: documents up to 1 MiB and nesting up to 64 levels. Page paths and local references may use ASCII letters, digits, `-`, `_`, `.`, and Japanese hiragana, katakana, the long vowel mark and kanji. Combining marks, kana punctuation, spaces and other characters are rejected, and a name is never normalized, so the bytes in the URL always name the file on the server. Percent-encode a Japanese name in a hand-written link, as in `?page=docs/%E4%BD%BF%E3%81%84%E6%96%B9.md`; the links the viewer generates are already encoded. Local query strings and fragments are not supported in the MVP. Raw HTML is displayed as text. External images and links using schemes other than `http`/`https` are not rendered as images or links.

## Security

Report vulnerabilities as described in [SECURITY.md](https://github.com/ENDOH-R/ai-first-markdown/blob/main/SECURITY.md). Never place drafts, credentials, or other secrets in `site/`, because every file there may be served directly.

## License

Choose either [MIT](../LICENSE-MIT) or [Apache-2.0](../LICENSE-APACHE). Third-party components retain their own licenses.
