# Publishing guide

1. [Download the prebuilt ZIP](https://github.com/ENDOH-R/ai-first-markdown/releases/download/v0.1.0/ai1stmd-0.1.0.zip) and extract it. The packaged sample is in Japanese. This English demo includes translated controls and sample pages.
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

Add a direct link to the file in `site/llms.txt`. Publish the contents of `site/` on your static host. Use ASCII paths and UTF-8 text.

[Deployment checklist](./next.md) · [Home](../index.md)
