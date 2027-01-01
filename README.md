# AI1stMD

[日本語](https://github.com/ENDOH-R/ai-first-markdown/blob/main/README.ja.md) · [Live demo](https://endoh-r.github.io/ai-first-markdown/en/) · [English ZIP](https://github.com/ENDOH-R/ai-first-markdown/releases/download/v0.4.0/ai1stmd-0.4.0-en.zip) · [Japanese ZIP](https://github.com/ENDOH-R/ai-first-markdown/releases/download/v0.4.0/ai1stmd-0.4.0.zip)

## Update a website by uploading one Markdown file

Suppose you need to correct one line in a product manual. With a static site generator, you edit the Markdown, rebuild the site to generate HTML, and publish the output.

With AI1stMD, **upload the edited Markdown file to replace the old one**. The viewer included in the ZIP reads that file in the visitor’s browser and displays headings, tables, and images. Content updates need no build step.

AI clients can fetch the same Markdown directly. You maintain one copy of the text for both audiences. Any static web host can serve the files without installing Rust or a database.

[Read the guide in the browser](https://endoh-r.github.io/ai-first-markdown/en/?page=docs/guide.md) · [View the same guide as Markdown](https://endoh-r.github.io/ai-first-markdown/en/docs/guide.md)

[![Open the English demo showing the rendered Markdown page](https://raw.githubusercontent.com/ENDOH-R/ai-first-markdown/main/docs/viewer-en.png)](https://endoh-r.github.io/ai-first-markdown/en/)

## Where to put the files

Extract the ZIP and replace the sample text in `site/index.md`. **Copy the contents of `site/` into your publishing directory**, keeping the folder structure intact. If your home page is `https://example.com/`, the entry file should be at `https://example.com/index.html`.

```text
Publishing directory/
├── index.html     Viewer entry point
├── index.md       Home page text
├── docs/          Additional Markdown pages
├── assets/        Images and other files
├── llms.txt       Document index for AI clients
├── style.css      Page styling
├── viewer/        Prebuilt viewer
└── _headers       MIME and security headers
```

Links under `## Documents` in `llms.txt` also appear as the viewer's document list, in the same order. A document missing from that list still opens through `?page=` or a link in the text, and a missing or broken index never changes how the article is shown.

Every heading gets a fixed id that the viewer derives from its text, and the link beside a heading shares it. Level 2 and 3 headings also appear in the in-page contents list, which scrolls to the chosen heading. A shared URL combines the document and the heading, like `…?page=docs/guide.md#h-add-a-page`, and opens at that heading. Because ids come from the heading text, renaming a heading or adding another one above it changes what an older shared URL points to (see the [guide](https://github.com/ENDOH-R/ai-first-markdown/blob/main/docs/guide.md)).

**Search, themes and code copying** — Type in the search box to search the titles and Markdown source of the first 50 listed documents, up to 5 MiB in total. You can match part of a Japanese phrase or use any capitalization for English words. Your query stays in the browser. Reload the page to search updated files. The header offers Auto, Light or Dark. Auto follows your system appearance, and the choice is remembered when your browser allows storage. Use **Copy** beside a code block to copy it with its indentation and line breaks. If the browser blocks clipboard access, select the code and press ⌘C or Ctrl+C.

### Standard web hosting

Use FTP or your host’s file manager to upload the contents of `site/` to the public directory, often called `public_html/`. Configure the MIME and security headers from `site/_headers` in the host’s settings. To add a manual to an existing site, upload them to `public_html/manual/` and open `https://example.com/manual/`.

### GitHub Pages

Put the contents of `site/` and an empty `.nojekyll` file at the root of a publishing branch such as `gh-pages`. Push the branch. In **Settings → Pages**, select **Deploy from a branch**, choose that branch and `/(root)`, then save. A project site opens at `https://<owner>.github.io/<repository>/`. GitHub Pages ignores `_headers`; use a host or proxy that allows response-header configuration if you need the bundled security headers.

### Cloudflare Pages

Create a Pages project using **Direct Upload**. Drag the extracted `site/` folder into the upload area and deploy it. Open `https://<project>.pages.dev/`. Cloudflare Pages reads `_headers`, including the MIME and security headers in this package; verify them after deployment with `curl -sSI`.

## Benefits of AI1stMD

1. **People and AI share one source.** Correct a step in a manual and the change appears in both the browser view and the Markdown an AI client retrieves.
2. **Small edits stay small.** Even in a 100-page manual, fixing a typo on one page takes a single file upload.
3. **AI tools can find relevant documents.** Group links by task in [llms.txt](https://endoh-r.github.io/ai-first-markdown/en/llms.txt) so tools that read the index can fetch the relevant Markdown directly.
4. **You can change hosts.** Start in a subdirectory of your existing website and keep the same folder structure if you move.
5. **Your writing can outlast the viewer.** The same Markdown files support the contents list, heading links and document search. You can edit them in any text editor.

---

The [user and developer guide](https://github.com/ENDOH-R/ai-first-markdown/blob/main/docs/guide.md) covers adding pages, enabling Obsidian-style links, hosting settings, local preview, builds, tests, and licensing. Security reports are handled under the [security policy](SECURITY.md).
