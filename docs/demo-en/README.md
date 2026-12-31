# English demo

[Open the English site](https://endoh-r.github.io/ai-first-markdown/en/) · [Open the Japanese site](https://endoh-r.github.io/ai-first-markdown/)

The Markdown samples and AI index in this directory are the content for the English demo. The published files, including the translated shell, diagram, and WebAssembly viewer, live in the [en directory on gh-pages](https://github.com/ENDOH-R/ai-first-markdown/tree/gh-pages/en).

The English viewer uses the v0.1.1 source with the text substitutions in [translations.json](translations.json). To reproduce the translated viewer, apply those substitutions to the matching string literals in a temporary copy of the Rust sources, then follow the [build instructions](../guide.md#build-the-viewer-and-serve-the-site). Place the generated bindings in the English site's viewer directory. Editing Markdown alone requires no rebuild.
