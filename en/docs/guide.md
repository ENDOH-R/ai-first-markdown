# Publishing guide

1. [Download the English ZIP](https://github.com/ENDOH-R/ai-first-markdown/releases/download/v0.4.1/ai1stmd-0.4.1-en.zip) and extract it. The English ZIP includes the viewer and these sample pages.
2. From the extracted folder, run the command below and open [the local site](http://127.0.0.1:8000/).
3. Edit `site/index.md` and reload the browser to see your changes.

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory site
```

## Add a page

Save your document as `site/docs/notes.md`. Link to it from the home page using the first line below. Use the second line to link back from the new page.

```markdown
[Notes](./docs/notes.md)
[Home](../index.md)
```

Add a direct link to the file in `site/llms.txt`. Publish the contents of `site/` on your static host. Save the text as UTF-8.

**To try Obsidian-style links**, add `data-wikilinks="true"` to the opening `<html lang="en">` tag in `site/index.html` and reload. From both this page and the home page, [[docs/overview|Overview]] opens `site/docs/overview.md`. With the default settings you see the double brackets instead.

[Deployment checklist](./next.md) · [Home](../index.md)
