# How AI1stMD works

The server delivers static files. The browser loads a small HTML shell, starts a Rust viewer compiled to WebAssembly and fetches the selected Markdown document. AI clients can fetch the document directly.

![One document, two reading paths](../assets/flow.svg)

## Relative links

This overview lives in `docs/overview.md`. Its image uses `../assets/flow.svg`, and the guide is just `./guide.md` away. Try following the link and using the browser’s Back button.

[Publishing guide](./guide.md) · [Home](../index.md)
