# AI1stMD

[日本語](README.ja.md) · Author [ENDOH-R](https://github.com/ENDOH-R)

Publish Markdown once. AI readers can fetch the original files over HTTP. People can read the same files in a browser, switch to the source, and share a page link.

**Status** — The Rust/WebAssembly viewer is in early development. No runnable viewer has been released yet.

## How it works

| Reader | Path through the planned static site |
|---|---|
| AI or HTTP client | llms.txt → docs/guide.md |
| Browser | index.html?page=docs/guide.md → Rust/WASM viewer → docs/guide.md |

The viewer is built ahead of time. Editing a document requires only updating its Markdown file. Maintain the optional discovery links in llms.txt by hand as pages change. A static host serves the files without a database or application server.

## Project documents

The [design](DESIGN.md), [development plan and acceptance tests](PLAN.md), and [agent instructions](AGENTS.md) are in Japanese. See the [security policy](SECURITY.md) before publishing content.

## License

Choose either [MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE). Third-party components retain their own licenses.
