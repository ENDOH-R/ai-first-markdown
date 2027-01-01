# English demo

[Open the English site](https://endoh-r.github.io/ai-first-markdown/en/) · [Open the Japanese site](https://endoh-r.github.io/ai-first-markdown/)

The Markdown samples, AI index, and English HTML shell in this directory are the
source for the English distribution and demo. `scripts/package.py --lang all`
combines them with the shared viewer and assets from `site/`.

The viewer chooses its interface language from the `lang` attribute of the HTML
shell (`en` or `ja`) and uses the Rust translation tables in
`crates/viewer/src/i18n.rs`. Packaging no longer rewrites Rust source strings or
depends on files from the published demo. Editing Markdown alone requires no
rebuild.
