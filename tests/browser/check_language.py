"""Boot one extracted distribution and confirm it speaks the expected language.

The Japanese and English archives share one WASM binary. The language comes from
the shell's `lang` attribute and the compiled-in `Strings` table, so each archive
must be exercised on its own: a normal page, a missing document, a rejected page
and a failed startup must all report in its language and keep a working source
link. Every scenario runs at the deployment root and under `/project/`, because
the viewer must stay inside whichever base it is served from.

Phase 4C builds the document list from `llms.txt`: the summary must be in the
archive's language and the entry for the open document must be marked.

Phase 4D adds the in-page contents list: the summary, the entry labels and the
per-heading link label must be in the archive's language, every entry must point
at a heading id on the page, and choosing one must move without another document
request.

Phase 4B adds a temporary `docs/使い方.md` to each prepared deployment. It must
open by its literal and by its percent-encoded name, keep the source link and
the fetched bytes on the same real file, rewrite a relative link and an image,
survive back and reload, and reject a bad UTF-8 name, an encoded separator,
double encoding, a space, a control character, a combining mark and a reference
above the base without requesting the target document.

Usage: check_language.py --site <extracted site dir> --lang {ja,en}
"""
import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
import tempfile
from urllib.parse import unquote

import server_control
from cdp import Browser, CDPError

# The OS picks the port when the server starts; main() replaces both values with
# the port the child reported before any check builds a URL.
PORT = 0
ORIGIN = f"http://127.0.0.1:{PORT}"
BASES = ("/", "/project/")

# Phase 4B: a Japanese file name must work like an ASCII one at both bases.
JAPANESE_DOC = "docs/使い方.md"
ENCODED_DOC = "docs/%E4%BD%BF%E3%81%84%E6%96%B9.md"
JAPANESE_MARKER = "日本語のファイル名"
JAPANESE_BODY = (
    "# 使い方\n\n"
    + JAPANESE_MARKER
    + "の文書です。\n\n"
    "[ガイド](./guide.md) と ![図](../assets/flow.svg)\n"
)

# Values the viewer must reject before any document request.
REJECTED_JAPANESE = (
    "docs/%FF.md",           # invalid UTF-8
    "docs/使い方%2Fメモ.md",  # encoded separator
    "docs%252F使い方.md",     # double encoding
    "docs/使い方 .md",        # space
    "docs/使い方%00.md",      # control character
    "docs/か\u3099.md",       # combining mark, same glyph as が
    "../使い方.md",           # outside the deployment base
)

# Phase 4C: the viewer shows the labels written in each archive's llms.txt
# verbatim, so every language names the same four targets in its own words.
DOCUMENTS_TARGETS = ("index.md", "docs/overview.md", "docs/guide.md", "docs/next.md")

EXPECTED = {
    "ja": {
        "lang": "ja",
        "rendered": "整形表示",
        "raw": "Markdown原文",
        "source_file": "原文ファイル",
        "llms": "AI向け目次",
        "documents": "文書一覧",
        "documents_items": ("Home", "Overview", "Guide", "Next"),
        "toc": "このページの目次",
        "toc_items": ("相対リンク", "画像", "長い表", "長いコード", "原文と目次"),
        "heading_link": "この見出しへのリンク",
        "startup": "ビューアを起動できませんでした",
        "missing": "（HTTP 404）",
        "rejected": "ページを表示できません",
        "loading": ("読み込み中…",),
    },
    "en": {
        "lang": "en",
        "rendered": "Preview",
        "raw": "Markdown",
        "source_file": "Source file",
        "llms": "AI index",
        "documents": "Documents",
        "documents_items": ("Home", "Overview", "Guide", "Checklist"),
        "toc": "On this page",
        "toc_items": ("Add a page",),
        "heading_link": "Link to this heading",
        "startup": "The viewer could not start",
        "missing": "(HTTP 404)",
        "rejected": "Cannot display this page",
        "loading": ("Loading…",),
    },
}

SNAPSHOT = """
(() => {
  const byId = (id) => document.getElementById(id);
  const article = byId("document"), error = byId("error");
  const raw = byId("raw"), rendered = byId("rendered");
  const rawLink = byId("raw-link"), llmsLink = byId("llms-link");
  const absolute = (value) => value == null ? null : new URL(value, location.href).href;
  return {
    lang: document.documentElement.lang,
    href: location.href,
    state: document.documentElement.dataset.viewer || "",
    articleText: article ? article.textContent : "",
    errorHidden: error ? error.hidden : null,
    errorText: error ? error.textContent : "",
    renderedLabel: rendered ? rendered.textContent.trim() : "",
    rawLabel: raw ? raw.textContent.trim() : "",
    sourceLabel: rawLink ? rawLink.textContent.trim() : "",
    sourceHref: rawLink ? absolute(rawLink.getAttribute("href")) : null,
    llmsLabel: llmsLink ? llmsLink.textContent.trim() : "",
    llmsHref: llmsLink ? absolute(llmsLink.getAttribute("href")) : null,
    documents: (() => {
      const nav = byId("documents");
      const details = nav ? nav.querySelector("details") : null;
      if (!nav || !details) return null;
      return {
        hidden: nav.hidden,
        open: details.open,
        summary: details.querySelector("summary").textContent.trim(),
        items: [...nav.querySelectorAll("a")].map(a => ({
          text: a.textContent.trim(),
          href: absolute(a.getAttribute("href")),
          current: a.getAttribute("aria-current")
        }))
      };
    })(),
    toc: (() => {
      const nav = byId("toc");
      const details = nav ? nav.querySelector("details") : null;
      if (!nav || !details) return null;
      return {
        hidden: nav.hidden,
        open: details.open,
        summary: details.querySelector("summary").textContent.trim(),
        items: [...nav.querySelectorAll("a")].map(a => ({
          text: a.textContent.trim(),
          fragment: a.getAttribute("href"),
          current: a.getAttribute("aria-current")
        }))
      };
    })(),
    headings: [...article.querySelectorAll("h1, h2, h3, h4")].map(h => ({
      tag: h.tagName.toLowerCase(),
      id: h.id,
      text: h.textContent.trim(),
      top: Math.round(h.getBoundingClientRect().top),
      anchor: (() => {
        const link = h.querySelector("a.heading-anchor");
        return link ? {
          fragment: link.getAttribute("href"),
          label: link.getAttribute("aria-label")
        } : null;
      })()
    })),
    hash: location.hash,
    viewportHeight: innerHeight,
    scrollY: Math.round(window.scrollY),
    documentHeight: document.documentElement.scrollHeight,
  };
})()
"""

WAIT_DOCUMENTS = """
new Promise((resolve) => {
  const start = performance.now();
  const tick = () => {
    const nav = document.getElementById("documents");
    if (nav && !nav.hidden) return resolve(true);
    if (performance.now() - start > 8000) return resolve(false);
    setTimeout(tick, 30);
  };
  tick();
})
"""

WAIT_SETTLED = """
new Promise((resolve) => {
  const start = performance.now();
  const tick = () => {
    const state = document.documentElement.dataset.viewer || "";
    const error = document.getElementById("error");
    if (state === "ready" || (error && !error.hidden)) return resolve(state || "error");
    if (performance.now() - start > 25000) return resolve("timeout:" + state);
    setTimeout(tick, 30);
  };
  tick();
})
"""

results = []


def record(name, ok, detail=""):
    results.append({"name": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (" | " + str(detail) if detail else ""))


def has_cjk(text):
    return any("\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff" for ch in text)


def prepare(base_dir, site):
    """Copy the archive into the deployment root plus a subdirectory copy."""
    root = base_dir / "root"
    shutil.copytree(site, root)
    shutil.copytree(site, root / "project")
    for broken in (root / "missing-wasm", root / "project" / "missing-wasm"):
        shutil.copytree(site, broken)
        (broken / "viewer/ai1stmd_bg.wasm").unlink()
    return root


def add_japanese_document(root):
    """Add one Japanese-named document to each prepared deployment."""
    for prefix in (root, root / "project"):
        (prefix / JAPANESE_DOC).write_text(JAPANESE_BODY, encoding="utf-8")


def start_server(root, requests, diagnostics):
    """Start the static server with its output in a child-only log.

    The parent must keep no pipe or duplicate handle open. `cdp.Browser` needs
    fd 3 and 4 for the DevTools pipe, and a lingering server handle used to be
    destroyed when Chrome claimed those numbers, leaving an EBADF at exit.
    """
    return server_control.start(root, requests, diagnostics)


def wait_ready(server, diagnostics=None, timeout=15.0):
    """Wait until this child is listening and answers its own probe token.

    A plain TCP accept was not enough: a leftover listener or a child that died
    before binding both looked ready. `server_control` reports the stage, the
    exit code, the last connection error and the elapsed time instead.
    """
    return server_control.wait_ready(server, timeout=timeout, diagnostics=diagnostics)


# Chrome answers with this when the navigation a command started replaced the
# JS context before a read-only evaluate got its reply.
CONTEXT_LOST = "Inspected target navigated or closed"


def navigation_entries(browser, session):
    """Chrome's history entries and the index of the open one.

    Both live in the browser, so reading them never disturbs the document.
    """
    history = browser.call("Page.getNavigationHistory", {}, session)
    entries = history.get("entries") or []
    index = history.get("currentIndex", 0)
    if type(index) is not int or not 0 <= index < len(entries):
        raise CDPError("Page.getNavigationHistory: no current entry")
    return entries, index


def current_url(browser, session):
    entries, index = navigation_entries(browser, session)
    return entries[index].get("url")


def same_url(expected, actual):
    """Whether Chrome stored `expected` as `actual`.

    Chrome percent-encodes the Japanese file name in the query, so the two are
    compared after decoding instead of byte for byte.
    """
    return actual is not None and unquote(actual) == unquote(expected)


def visit(browser, session, url, timeout=40.0):
    """Navigate and return the settled state of the document at `url`.

    `Page.navigate` answers before the new document replaces the old one, so an
    evaluate can still reach the old context: it then returns that document's
    state, or Chrome reports -32000 because the context is being torn down.
    WAIT_SETTLED is read-only, so it is repeated until the browser itself
    reports `url`; every other CDP error, and a URL that never arrives within
    `timeout`, is raised instead of being hidden.
    """
    browser.take_events("Page.loadEventFired")
    browser.navigate(session, url)
    deadline = time.time() + timeout
    while True:
        try:
            state = browser.evaluate(session, WAIT_SETTLED)
        except CDPError as error:
            if CONTEXT_LOST not in str(error) or time.time() >= deadline:
                raise
            time.sleep(0.05)
            continue
        actual = current_url(browser, session)
        if same_url(url, actual):
            return state
        if time.time() >= deadline:
            raise CDPError(f"navigate: expected {url}, got {actual}")
        time.sleep(0.05)


def go_back(browser, session):
    """Return to the previous history entry without evaluating page JS.

    `Runtime.evaluate` awaits its reply, so `history.back()` destroyed the
    context that reply needed and Chrome answered -32000.
    Page.navigateToHistoryEntry acts on the target instead.
    """
    entries, index = navigation_entries(browser, session)
    if index == 0:
        raise CDPError("history.back: no previous entry")
    previous = entries[index - 1].get("id")
    if previous is None:
        raise CDPError("history.back: previous entry has no id")
    browser.call("Page.navigateToHistoryEntry", {"entryId": previous}, session)


def reload_page(browser, session, timeout=40.0):
    """Reload through CDP and wait for the load the reload itself starts.

    `location.reload()` inside `Runtime.evaluate` tore down the context that the
    awaited reply still needed. The load event of the document already finished
    is dropped first, so the wait cannot be satisfied by the old page.
    """
    browser.take_events("Page.loadEventFired")
    browser.call("Page.reload", {}, session)
    browser.wait_event("Page.loadEventFired", timeout, session_id=session)


def snap(browser, session):
    return browser.evaluate(session, SNAPSHOT)


def page_url(base, value):
    return ORIGIN + base + "?page=" + value


def document_requests(requests):
    """Document GET paths recorded so far, in arrival order."""
    return [line.split(" ", 1)[1] for line in
            requests.read_text(encoding="utf-8").splitlines()
            if line.startswith("GET ") and line.endswith(".md")]


def heading_positions(value):
    return {heading["id"]: heading["top"] for heading in value["headings"]}


def at_top(value, anchor, tolerance=40):
    """Whether the heading sits at the top of the viewport."""
    place = heading_positions(value).get(anchor)
    return place is not None and 0 <= place <= tolerance


def reached(value, anchor, tolerance=40):
    """Whether the view really moved to the heading.

    A short document cannot scroll its last heading to the top: the English
    guide ends a few hundred pixels down, so a visible heading counts once the
    page has also reached its bottom edge. Long fixtures are still checked with
    `at_top` alone by run_tests.py.
    """
    if at_top(value, anchor, tolerance):
        return True
    place = heading_positions(value).get(anchor)
    if place is None or place < 0:
        return False
    height = value.get("viewportHeight") or 0
    total = value.get("documentHeight") or 0
    return (0 <= place < height and total > 0 and
            (value.get("scrollY") or 0) + height >= total - 1)


def wait_moved(browser, session, fragment, timeout=10.0):
    """Wait for the fragment and the contents marker to settle together."""
    deadline = time.time() + timeout
    while True:
        try:
            value = snap(browser, session)
        except CDPError:
            value = None
        if (value and value["hash"] == fragment and value["toc"] and
                any(item["fragment"] == fragment and item["current"] == "location"
                    for item in value["toc"]["items"])):
            return value
        if time.time() >= deadline:
            return value if value is not None else snap(browser, session)
        time.sleep(0.05)


def wait_documents(browser, session):
    """Wait for the index beside the article, then snapshot it."""
    try:
        shown = browser.evaluate(session, WAIT_DOCUMENTS, timeout=12.0)
    except CDPError:
        shown = False
    return shown, snap(browser, session)


def check_labels(browser, session, expected, label, base):
    value = snap(browser, session)
    record(label + ": lang属性", value["lang"] == expected["lang"], value["lang"])
    record(label + ": 整形表示の表示名", value["renderedLabel"] == expected["rendered"],
           value["renderedLabel"])
    record(label + ": Markdown原文の表示名", value["rawLabel"] == expected["raw"],
           value["rawLabel"])
    record(label + ": AI向け目次の表示名", value["llmsLabel"] == expected["llms"],
           value["llmsLabel"])
    record(label + ": 目次リンク先", value["llmsHref"] == ORIGIN + base + "llms.txt",
           value["llmsHref"])


def check_normal(browser, session, expected, lang, base):
    label = "通常画面" + base
    state = visit(browser, session, page_url(base, "docs/guide.md"))
    value = snap(browser, session)
    record(label + ": 本文を描画", state == "ready" and value["articleText"].strip() != "",
           (state, value["articleText"][:40]))
    record(label + ": エラー非表示", value["errorHidden"] is True, value["errorHidden"])
    check_labels(browser, session, expected, label, base)
    shown, value = wait_documents(browser, session)
    record(label + ": 文書一覧を表示", shown and value["documents"] is not None,
           value["documents"])
    record(label + ": 文書一覧の表示名", value["documents"] is not None and
           value["documents"]["summary"] == expected["documents"],
           value["documents"])
    record(label + ": 文書一覧の項目",
           value["documents"] is not None and
           [item["text"] for item in value["documents"]["items"]] ==
           list(expected["documents_items"]) and
           [item["href"] for item in value["documents"]["items"]] ==
           [ORIGIN + base + "?page=" + target for target in DOCUMENTS_TARGETS],
           value["documents"]["items"] if value["documents"] else None)
    record(label + ": 文書一覧の現在ページ",
           value["documents"] is not None and
           [item["current"] for item in value["documents"]["items"]] ==
           [None, None, "page", None],
           value["documents"]["items"] if value["documents"] else None)
    record(label + ": 文書一覧は広い画面で開く",
           value["documents"] is not None and value["documents"]["open"] is True,
           value["documents"]["open"] if value["documents"] else None)
    record(label + ": 原文リンクの表示名", value["sourceLabel"] == expected["source_file"],
           value["sourceLabel"])
    record(label + ": 原文リンク先", value["sourceHref"] == ORIGIN + base + "docs/guide.md",
           value["sourceHref"])
    if lang == "en":
        record(label + ": 英語表示に日本語なし",
               not has_cjk(value["errorText"] + value["sourceLabel"] + value["articleText"]),
               value["articleText"][:40])
    else:
        record(label + ": 日本語で表示", "利用ガイド" in value["articleText"],
               value["articleText"][:40])

    label = "トップ" + base
    state = visit(browser, session, ORIGIN + base)
    value = snap(browser, session)
    record(label + ": 本文を描画", state == "ready" and value["articleText"].strip() != "", state)
    record(label + ": 原文リンク先", value["sourceHref"] == ORIGIN + base + "index.md",
           value["sourceHref"])
    record(label + ": 原文リンクの表示名", value["sourceLabel"] == expected["source_file"],
           value["sourceLabel"])


def check_contents(browser, session, expected, lang, base, requests):
    """Phase 4D: the contents list is localized and jumps without a fetch."""
    label = "ページ内目次" + base
    requests.write_bytes(b"")
    state = visit(browser, session, page_url(base, "docs/guide.md"))
    value = snap(browser, session)
    toc = value["toc"]
    record(label + ": 表示", state == "ready" and toc is not None and toc["hidden"] is False,
           toc)
    record(label + ": 言語別の見出し", toc is not None and toc["summary"] == expected["toc"],
           toc["summary"] if toc else None)
    record(label + ": 見出しの記載順",
           toc is not None and
           tuple(item["text"] for item in toc["items"]) == expected["toc_items"],
           toc["items"] if toc else None)
    headings = {heading["id"]: heading for heading in value["headings"]}
    listed = [heading["id"] for heading in value["headings"]
              if heading["tag"] in ("h2", "h3")]
    record(label + ": 目次と見出しIDが一致",
           toc is not None and
           [item["fragment"] for item in toc["items"]] == ["#" + id for id in listed] and
           all(item["fragment"][1:] in headings for item in toc["items"]),
           [item["fragment"] for item in toc["items"]] if toc else None)
    record(label + ": 見出しリンクの表示名",
           all(heading["anchor"] is not None and
               heading["anchor"]["fragment"] == "#" + heading["id"] and
               heading["anchor"]["label"] == expected["heading_link"]
               for heading in value["headings"]),
           [heading["anchor"] for heading in value["headings"]][:3])
    if lang == "en" and toc:
        record(label + ": 英語表示に日本語なし",
               not has_cjk(toc["summary"] + "".join(item["text"] for item in toc["items"])),
               toc)

    # R2: the load above must fetch the document exactly once. The log is
    # cleared again right before the click, so the check below counts only the
    # jump's own traffic instead of blaming the initial GET on the jump.
    initial = document_requests(requests)
    record(label + ": 初回表示で本文を取得", initial == [base + "docs/guide.md"], initial)

    first = toc["items"][0]["fragment"] if toc and toc["items"] else None
    if first:
        requests.write_bytes(b"")
        browser.evaluate(
            session,
            "(() => { const link = [...document.querySelectorAll('#toc a')]"
            ".find(a => a.getAttribute('href') === %s);"
            " if (link) link.click(); return true; })()" % json.dumps(first),
        )
        moved = wait_moved(browser, session, first)
        target = first[1:]
        record(label + ": 移動先のURL", moved["hash"] == first, moved["hash"])
        # R2: a short tail cannot reach the top, so the heading may stay
        # visible with the page already at its bottom edge.
        record(label + ": 移動先の位置", reached(moved, target),
               (heading_positions(moved).get(target), moved.get("scrollY"),
                moved.get("viewportHeight"), moved.get("documentHeight")))
        flags = [item["current"] for item in moved["toc"]["items"]] if moved["toc"] else []
        record(label + ": 現在の項目",
               moved["toc"] is not None and
               flags == ["location"] + [None] * (len(flags) - 1), flags)
        fetched = [line for line in requests.read_text(encoding="utf-8").splitlines()
                   if line.startswith("GET ") and ".md" in line]
        record(label + ": 同一文書内の移動で再取得しない", fetched == [], fetched)


def check_missing_document(browser, session, expected, lang, base):
    label = "404" + base
    visit(browser, session, page_url(base, "docs/missing.md"))
    value = snap(browser, session)
    record(label + ": エラーを表示", value["errorHidden"] is False, value["errorHidden"])
    record(label + ": 言語別のHTTP表記", expected["missing"] in value["errorText"],
           value["errorText"])
    record(label + ": 原文リンクを維持",
           value["sourceHref"] == ORIGIN + base + "docs/missing.md", value["sourceHref"])
    shown, value = wait_documents(browser, session)
    record(label + ": 文書一覧は使える", shown and value["documents"] is not None,
           value["documents"])
    record(label + ": 原文リンクの表示名", value["sourceLabel"] == expected["source_file"],
           value["sourceLabel"])
    if lang == "en":
        record(label + ": 英語表示に日本語なし", not has_cjk(value["errorText"]),
               value["errorText"])
    else:
        record(label + ": 日本語で表示", has_cjk(value["errorText"]), value["errorText"])


def check_rejected_document(browser, session, expected, base):
    label = "拒否URL" + base
    visit(browser, session, page_url(base, "../AGENTS.md"))
    value = snap(browser, session)
    record(label + ": エラーを表示", value["errorHidden"] is False, value["errorHidden"])
    record(label + ": 言語別の案内", expected["rejected"] in value["errorText"],
           value["errorText"])
    record(label + ": 本文を取得しない",
           value["articleText"].strip() in ("", *expected["loading"]),
           value["articleText"][:40])
    record(label + ": トップ原文への案内", value["sourceHref"] == ORIGIN + base + "index.md",
           value["sourceHref"])
    record(label + ": 文書一覧は表示しない", value["documents"] is None, value["documents"])


def wait_for_document(browser, session, marker, timeout=25.0):
    """Wait until a navigation or reload finished and the body has `marker`."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            state = browser.evaluate(session, WAIT_SETTLED)
            value = snap(browser, session)
        except CDPError:
            state, value = "", {"articleText": ""}
        if state == "ready" and marker in value["articleText"]:
            return True
        time.sleep(0.15)
    return False


def check_japanese_document(browser, session, expected, base):
    label = "日本語ファイル名" + base
    for value in (JAPANESE_DOC, ENCODED_DOC):
        state = visit(browser, session, page_url(base, value))
        shown = snap(browser, session)
        record(label + ": 本文を描画 " + value,
               state == "ready" and JAPANESE_MARKER in shown["articleText"],
               (state, shown["articleText"][:40]))
        record(label + ": 原文リンクは実ファイル " + value,
               shown["sourceHref"] == ORIGIN + base + ENCODED_DOC, shown["sourceHref"])
    source = browser.evaluate(
        session,
        "fetch(document.getElementById('raw-link').href).then((r) => r.text())",
    )
    record(label + ": 原文と表示が同じ実ファイル", source == JAPANESE_BODY,
           (source or "")[:40])
    image = browser.evaluate(
        session,
        "(() => { const img = document.querySelector('#document img');"
        " return img ? img.getAttribute('src') : null; })()",
    )
    record(label + ": 画像は実ファイル", image == "assets/flow.svg", image)
    link = browser.evaluate(
        session,
        "(() => { const link = [...document.querySelectorAll('#document a')]"
        ".find((a) => a.textContent.trim() === 'ガイド');"
        " return link ? link.getAttribute('href') : null; })()",
    )
    record(label + ": 相対リンクを ?page= に変換", link == "./?page=docs/guide.md", link)

    visit(browser, session, ORIGIN + base + "?page=docs/guide.md")
    go_back(browser, session)
    record(label + ": 戻るで元の文書",
           wait_for_document(browser, session, JAPANESE_MARKER), "history.back")
    reload_page(browser, session)
    record(label + ": 再読込で同じ文書",
           wait_for_document(browser, session, JAPANESE_MARKER), "reload")


def check_rejected_japanese(browser, session, expected, base, requests):
    for value in REJECTED_JAPANESE:
        label = "拒否(日本語)" + base + " " + value
        requests.write_bytes(b"")
        visit(browser, session, page_url(base, value))
        shown = snap(browser, session)
        record(label + ": エラーを表示", shown["errorHidden"] is False, shown["errorHidden"])
        record(label + ": 言語別の案内", expected["rejected"] in shown["errorText"],
               shown["errorText"])
        fetched = [line for line in requests.read_text(encoding="utf-8").splitlines()
                   if line.startswith("GET ") and ".md" in line]
        record(label + ": 対象への通信ゼロ", fetched == [], fetched)


def check_startup_failure(browser, session, expected, lang, base):
    label = "起動失敗" + base
    visit(browser, session, ORIGIN + base + "missing-wasm/")
    value = snap(browser, session)
    record(label + ": 案内を表示", value["errorHidden"] is False, value["errorHidden"])
    record(label + ": 言語別の案内", expected["startup"] in value["errorText"],
           value["errorText"])
    record(label + ": 本文を残さない", value["articleText"].strip() == "",
           value["articleText"][:40])
    record(label + ": 原文リンク",
           value["sourceHref"] == ORIGIN + base + "missing-wasm/index.md", value["sourceHref"])
    if lang == "en":
        record(label + ": 英語表示に日本語なし", not has_cjk(value["errorText"]),
               value["errorText"])
    else:
        record(label + ": 日本語で表示", has_cjk(value["errorText"]), value["errorText"])


def run_checks(server, diagnostics, workspace, requests, args, expected):
    """Exercise both deployment bases against one ready server.

    main() owns the server and stops it exactly once whatever happens here,
    including a startup that never became ready and a Chrome that would not
    start. Chrome is closed first, in this function's own finally.
    """
    global PORT, ORIGIN
    wait_ready(server, diagnostics)
    PORT = server.port
    ORIGIN = server.origin
    print(f"static server {ORIGIN} (pid {server.pid})")
    browser = Browser(os.path.join(workspace, "profile"))
    try:
        session = browser.open_page()
        for base in BASES:
            check_normal(browser, session, expected, args.lang, base)
            check_missing_document(browser, session, expected, args.lang, base)
            check_rejected_document(browser, session, expected, base)
            check_startup_failure(browser, session, expected, args.lang, base)
            check_japanese_document(browser, session, expected, base)
            check_rejected_japanese(browser, session, expected, base, requests)
            check_contents(browser, session, expected, args.lang, base, requests)
    finally:
        browser.close()


def main():
    global PORT, ORIGIN
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, required=True)
    parser.add_argument("--lang", choices=("ja", "en"), required=True)
    args = parser.parse_args()

    expected = EXPECTED[args.lang]
    site = args.site.resolve()
    with tempfile.TemporaryDirectory() as workspace:
        base_dir = Path(workspace)
        root = prepare(base_dir, site)
        add_japanese_document(root)
        requests = base_dir / "requests.log"
        diagnostics = base_dir / "server.log"
        server = start_server(root, requests, diagnostics)
        try:
            run_checks(server, diagnostics, workspace, requests, args, expected)
        finally:
            server_control.stop(server)

    failed = [item for item in results if not item["ok"]]
    print(f"\n{args.lang}: {len(results) - len(failed)}/{len(results)} checks passed")
    if failed:
        print("FAILED:")
        for item in failed:
            print(" - " + item["name"] + " | " + str(item["detail"]))
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except (CDPError, RuntimeError) as error:
        print(f"error: language check failed: {error}", file=sys.stderr)
        sys.exit(1)
