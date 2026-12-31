# AI1stMD

[日本語](README.ja.md) · [Live demo](https://endoh-r.github.io/ai-first-markdown/en/) · [English ZIP](https://github.com/ENDOH-R/ai-first-markdown/releases/download/v0.1.0/ai1stmd-0.1.0-en.zip) · [Japanese ZIP](https://github.com/ENDOH-R/ai-first-markdown/releases/download/v0.1.0/ai1stmd-0.1.0.zip)

## Update a website by uploading one Markdown file

Suppose you need to correct one line in a product manual. With a static site generator, you edit the Markdown, rebuild the site to generate HTML, and publish the output.

With AI1stMD, **upload the edited Markdown file to replace the old one**. The viewer included in the ZIP reads that file in the visitor’s browser and displays headings, tables, and images. Content updates need no build step.

AI clients can fetch the same Markdown directly. You maintain one copy of the text for both audiences. Any static web host can serve the files without installing Rust or a database.

[Read the guide in the browser](https://endoh-r.github.io/ai-first-markdown/en/?page=docs/guide.md) · [View the same guide as Markdown](https://endoh-r.github.io/ai-first-markdown/en/docs/guide.md)

[![Open the English demo showing the rendered Markdown page](docs/viewer-en.png)](https://endoh-r.github.io/ai-first-markdown/en/)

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
└── _headers       Cloudflare Pages settings
```

### Standard web hosting

Use FTP or your host’s file manager to upload the contents of `site/` to the public directory, often called `public_html/`. To add a manual to an existing site, upload them to `public_html/manual/` and open `https://example.com/manual/`.

### GitHub Pages

Put the contents of `site/` and an empty `.nojekyll` file at the root of a publishing branch such as `gh-pages`. Push the branch. In **Settings → Pages**, select **Deploy from a branch**, choose that branch and `/(root)`, then save. A project site opens at `https://<owner>.github.io/<repository>/`.

### Cloudflare Pages

Create a Pages project using **Direct Upload**. Drag the extracted `site/` folder into the upload area and deploy it. Open `https://<project>.pages.dev/`.

---

The [user and developer guide](https://github.com/ENDOH-R/ai-first-markdown/blob/main/docs/guide.md) covers adding pages, hosting settings, local preview, builds, tests, and licensing.
