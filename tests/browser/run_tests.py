import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

from pathlib import Path
import tempfile
import server_control
from cdp import Browser, CDPError
# The ja archive is the default deployment; its labels live with the rest of
# the language expectations so the two harnesses cannot drift apart.
from check_language import DOCUMENTS_TARGETS, EXPECTED as LANGUAGE_EXPECTED

# Phase 4D: the ja guide's level 2 headings, in document order. LONG_TABLE is
# the long-table entry in that list; it is heading 3 on the page because the
# level 1 title comes first.
TOC_LABELS = tuple(LANGUAGE_EXPECTED["ja"]["toc_items"])
LONG_TABLE = 2

HERE = Path(__file__).resolve().parent
workspace = tempfile.TemporaryDirectory()
BASE = workspace.name
ROOT = os.path.join(BASE, "root")
LOG = os.path.join(BASE, "requests.log")
DIAGNOSTICS = os.path.join(BASE, "server.log")
# The OS picks the port when the server starts; main() replaces both values with
# the port the child reported before any check builds a URL.
PORT = 0
ORIGIN = f"http://127.0.0.1:{PORT}"

results = []


def record(name, ok, detail=""):
    results.append({"name": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (" | " + str(detail) if detail else ""))


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def log_lines():
    if not os.path.exists(LOG):
        return []
    with open(LOG, encoding="utf-8") as handle:
        return [line.strip() for line in handle if line.strip()]


def reset_log():
    with open(LOG, "w", encoding="utf-8") as handle:
        handle.write("")


def md_requests():
    return [line for line in log_lines() if line.startswith("GET ") and line.endswith(".md")]


def request_count(path):
    return sum(1 for line in log_lines() if line == "GET " + path)


def response_finished(path):
    return any(line == "DONE " + path for line in log_lines())


WAIT_READY = """
new Promise((resolve) => {
  const start = performance.now();
  const tick = () => {
    const state = document.documentElement.dataset.viewer || "";
    if (state === "ready") return resolve("ready");
    if (performance.now() - start > 25000) return resolve("timeout:" + state);
    setTimeout(tick, 30);
  };
  tick();
})
"""

SNAPSHOT = """
(() => {
  const byId = (id) => document.getElementById(id);
  const article = byId("document"), source = byId("source"), error = byId("error");
  const raw = byId("raw"), rendered = byId("rendered"), rawLink = byId("raw-link");
  const llmsLink = byId("llms-link");
  const alt = document.querySelector('link[rel="alternate"]');
  const absolute = (value) => value == null ? null : new URL(value, location.href).href;
  const wrap = article.querySelector(".table-wrap");
  const pre = article.querySelector("pre");
  return {
    href: location.href,
    pathname: location.pathname,
    search: location.search,
    state: document.documentElement.dataset.viewer,
    title: document.title,
    articleText: article.textContent,
    sourceText: source.textContent,
    sourceHidden: source.hidden,
    articleHidden: article.hidden,
    errorHidden: error.hidden,
    errorText: error.textContent,
    renderedDisabled: rendered.disabled,
    rawDisabled: raw.disabled,
    renderedPressed: rendered.getAttribute("aria-pressed"),
    rawPressed: raw.getAttribute("aria-pressed"),
    rawLabel: rawLink.textContent,
    rawHref: rawLink.getAttribute("href"),
    rawResolved: absolute(rawLink.getAttribute("href")),
    llmsResolved: absolute(llmsLink.getAttribute("href")),
    altResolved: alt ? new URL(alt.href).href : null,
    images: [...article.querySelectorAll("img")].map(i => ({
      attr: i.getAttribute("src"),
      resolved: absolute(i.getAttribute("src")),
      alt: i.getAttribute("alt")
    })),
    links: [...article.querySelectorAll("a")].map(a => ({
      text: a.textContent.trim(),
      attr: a.getAttribute("href"),
      resolved: absolute(a.getAttribute("href")),
      rel: a.getAttribute("rel"),
      marker: a.classList.contains("heading-anchor")
    })),
    tableWrap: wrap ? {
      overflowX: getComputedStyle(wrap).overflowX,
      clientWidth: wrap.clientWidth,
      scrollWidth: wrap.scrollWidth
    } : null,
    pre: pre ? {
      overflowX: getComputedStyle(pre).overflowX,
      clientWidth: pre.clientWidth,
      scrollWidth: pre.scrollWidth
    } : null,
    bodyWidth: document.documentElement.scrollWidth,
    viewport: innerWidth,
    viewportHeight: innerHeight,
    scrollY: Math.round(scrollY),
    documentHeight: document.documentElement.scrollHeight,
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
          resolved: absolute(a.getAttribute("href")),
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
          resolved: absolute(a.getAttribute("href")),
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
    hash: location.hash
  };
})()
"""

WAIT_DOCUMENTS = """
new Promise((resolve) => {
  const nav = document.getElementById("documents");
  const start = performance.now();
  const tick = () => {
    if (nav && !nav.hidden) return resolve(true);
    if (performance.now() - start > %d) return resolve(false);
    setTimeout(tick, 30);
  };
  tick();
})
"""


def wait_document(session, browser, url, timeout=30.0):
    expected = json.dumps(url)
    expression = """(() => {
      try {
        return {
          match: location.href === new URL(%s).href,
          ready: document.readyState,
          hasDocument: !!document.getElementById("document"),
          href: location.href
        };
      } catch (error) {
        return {error: String(error), href: location.href};
      }
    })()""" % expected
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            value = browser.evaluate(session, expression, timeout=5.0)
        except CDPError as error:
            last = str(error)
            time.sleep(0.05)
            continue
        last = value
        if value.get("match") and value.get("ready") == "complete" and value.get("hasDocument"):
            return value
        time.sleep(0.05)
    raise CDPError("document did not load: " + json.dumps(last))


def navigate(session, browser, url):
    browser.take_events("Page.loadEventFired")
    result = browser.call("Page.navigate", {"url": url}, session)
    if result.get("errorText"):
        raise CDPError("navigate: " + result["errorText"])
    wait_document(session, browser, url)
    return browser.evaluate(session, WAIT_READY)


def snapshot(session, browser):
    return browser.evaluate(session, SNAPSHOT)


def poll(session, browser, predicate, timeout=25.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            value = browser.evaluate(
                session,
                "({href: location.href, state: document.documentElement.dataset.viewer || '', title: document.title})",
                timeout=5.0,
            )
        except CDPError as error:
            last = str(error)
            time.sleep(0.05)
            continue
        last = value
        if predicate(value):
            return value
        time.sleep(0.05)
    return {"timeout": True, "last": last}


def click_text(session, browser, text):
    expression = """(() => {
      const link = [...document.querySelectorAll("#document a")]
        .find(a => a.textContent.trim() === %s);
      if (!link) return false;
      link.click();
      return true;
    })()""" % json.dumps(text)
    return browser.evaluate(session, expression)


def page_url(base, value):
    return ORIGIN + base + "?page=" + value


def wait_documents(session, browser, timeout=12.0):
    """Wait for the list beside the article and return its snapshot.

    Negative cases pass a short timeout: the list must stay hidden, so the
    wait itself is the check.
    """
    deadline = time.time() + timeout
    while True:
        window = max(0.2, min(4.0, deadline - time.time()))
        try:
            shown = browser.evaluate(session, WAIT_DOCUMENTS % int(window * 1000),
                                     timeout=window + 3.0)
        except CDPError:
            shown = False
        if shown:
            return snapshot(session, browser)["documents"]
        if time.time() >= deadline:
            return None
        time.sleep(0.02)


def check_direct_fetches(base, folder):
    for name, mime in [("index.md", "text/markdown"), ("docs/guide.md", "text/markdown"),
                       ("llms.txt", "text/plain"), ("viewer/ai1stmd_bg.wasm", "application/wasm")]:
        output = Path(BASE) / "curl-response"
        status, content_type = subprocess.check_output([
            "curl", "-q", "--silent", "--show-error", "--max-time", "10",
            "--noproxy", "*", "--output", str(output), "--write-out",
            "%{http_code} %{content_type}", ORIGIN + base + name,
        ], text=True).split(" ", 1)
        body = output.read_bytes()
        record(base + name + " HTTP 200", status == "200", status)
        expected = mime if name.endswith(".wasm") else mime + "; charset=utf-8"
        record(base + name + " MIME", content_type.lower() == expected, content_type)
        record(base + name + " ファイル一致", body == (Path(folder) / name).read_bytes())
        if not name.endswith(".wasm"):
            text = body.decode("utf-8")
            if name == "llms.txt":
                record(base + " 目次", all(token in text for token in
                       ("index.md", "docs/overview.md", "docs/guide.md", "docs/next.md")))


def check_failures(session, browser):
    navigate(session, browser, page_url("/project/", "offline.md"))
    snap = snapshot(session, browser)
    record("通信断と原文案内", not snap["errorHidden"] and "ネットワーク" in snap["errorText"]
           and snap["rawResolved"] == ORIGIN + "/project/offline.md")
    navigate(session, browser, ORIGIN + "/missing-wasm/")
    snap = snapshot(session, browser)
    record("WASM欠落と原文案内", not snap["errorHidden"] and "起動" in snap["errorText"]
           and snap["rawResolved"] == ORIGIN + "/missing-wasm/index.md")


def check_base(session, browser, base, folder):
    guide_text = read(os.path.join(folder, "docs", "guide.md"))
    next_text = read(os.path.join(folder, "docs", "next.md"))
    index_text = read(os.path.join(folder, "index.md"))
    label = base

    # --- direct page link ------------------------------------------------
    browser.take_events("Network.requestWillBeSent")
    reset_log()
    state = navigate(session, browser, page_url(base, "docs/guide.md"))
    snap = snapshot(session, browser)
    record(f"{label} 直接リンク: ready", state == "ready", state)
    record(f"{label} 直接リンク: タイトル", snap["title"] == "利用ガイド", snap["title"])
    record(
        f"{label} 直接リンク: 本文",
        "相対リンク" in snap["articleText"] and "長い表" in snap["articleText"],
    )
    record(f"{label} 直接リンク: 原文一致", snap["sourceText"] == guide_text,
           f"{len(snap['sourceText'])} vs {len(guide_text)}")
    expected_guide = ORIGIN + base + "docs/guide.md"
    record(f"{label} 原文リンクの解決先", snap["rawResolved"] == expected_guide,
           snap["rawResolved"])
    record(f"{label} alternateリンクの解決先", snap["altResolved"] == expected_guide,
           snap["altResolved"])
    record(f"{label} 文書取得は1回", md_requests() == ["GET " + base + "docs/guide.md"],
           md_requests())
    documents = wait_documents(session, browser)
    record(f"{label} 文書一覧: 記載順の4件",
           documents is not None and
           [item["text"] for item in documents["items"]] ==
           list(LANGUAGE_EXPECTED["ja"]["documents_items"]) and
           [item["resolved"] for item in documents["items"]] ==
           [ORIGIN + base + "?page=" + target for target in DOCUMENTS_TARGETS],
           documents["items"] if documents else None)
    record(f"{label} 文書一覧: 現在ページ",
           documents is not None and
           [item["current"] for item in documents["items"]] ==
           [None, None, "page", None],
           documents["items"] if documents else None)
    record(f"{label} 目次取得は llms.txt のみ",
           request_count(base + "llms.txt") >= 1 and
           not any(line.startswith("GET ") and line.endswith(".md") and
                   line != "GET " + base + "docs/guide.md" for line in log_lines()),
           log_lines())
    images = snap["images"]
    record(
        f"{label} 画像の解決先",
        len(images) == 1 and images[0]["resolved"] == ORIGIN + base + "assets/flow.svg",
        images,
    )
    browser.evaluate(
        session,
        "(() => { const image = document.querySelector('#document img'); if (image) image.scrollIntoView({block: 'center'}); return true; })()",
    )
    time.sleep(0.4)
    record(f"{label} 画像取得は1回", request_count(base + "assets/flow.svg") == 1,
           request_count(base + "assets/flow.svg"))
    texts = [link["text"] for link in snap["links"]]
    record(f"{label} 有効リンク", all(t in texts for t in ("概要", "次の文書", "トップ")), texts)
    record(f"{label} 基点外リンクは文字", "基点外の文書" in snap["articleText"] and "基点外の文書" not in texts)
    record(f"{label} 外部画像は代替テキスト", "外部画像" in snap["articleText"] and
           all("example.com" not in (image["resolved"] or "") for image in images))
    external = next((link for link in snap["links"] if link["text"] == "外部サイト"), None)
    record(
        f"{label} 外部リンク",
        external is not None and external["resolved"] == "https://example.com/" and
        external["rel"] == "noopener noreferrer",
        external,
    )
    record(
        f"{label} 起動直後の操作",
        snap["renderedDisabled"] is False and snap["rawDisabled"] is False and
        snap["errorHidden"] is True,
    )
    hosts = sorted({
        event["params"]["request"]["url"].split("/")[2]
        for event in browser.take_events("Network.requestWillBeSent")
        if "://" in event["params"]["request"]["url"]
    })
    record(f"{label} 外部ホストへの通信なし", hosts == ["127.0.0.1:" + str(PORT)], hosts)

    # --- index and navigation -------------------------------------------
    state = navigate(session, browser, page_url(base, "index.md"))
    snap = snapshot(session, browser)
    record(f"{label} index.md 直接指定", state == "ready" and snap["title"] == "AI1stMD",
           snap["title"])
    record(f"{label} index.md 原文リンク", snap["rawResolved"] == ORIGIN + base + "index.md",
           snap["rawResolved"])
    record(f"{label} index.md 画像", snap["images"] and
           snap["images"][0]["resolved"] == ORIGIN + base + "assets/flow.svg", snap["images"])

    navigate(session, browser, page_url(base, "docs/guide.md"))
    record(f"{label} 次へリンクを押せる", click_text(session, browser, "次の文書") is True)
    polled = poll(session, browser, lambda v: v.get("href") == ORIGIN + base + "?page=docs/next.md" and v.get("state") == "ready")
    snap = snapshot(session, browser)
    record(f"{label} ./next.md の移動先", polled.get("href") == ORIGIN + base + "?page=docs/next.md",
           polled)
    record(f"{label} next タイトル・原文", snap["title"] == "次の文書" and snap["sourceText"] == next_text,
           snap["title"])
    record(f"{label} next 原文リンク", snap["rawResolved"] == ORIGIN + base + "docs/next.md",
           snap["rawResolved"])

    record(f"{label} 戻るリンクを押せる", click_text(session, browser, "利用ガイドへ戻る") is True)
    poll(session, browser, lambda v: v.get("href") == ORIGIN + base + "?page=docs/guide.md" and v.get("state") == "ready")
    snap = snapshot(session, browser)
    record(f"{label} ./guide.md の移動先", snap["title"] == "利用ガイド" and snap["sourceText"] == guide_text)

    record(f"{label} トップリンクを押せる", click_text(session, browser, "トップ") is True)
    poll(session, browser, lambda v: v.get("href") == ORIGIN + base + "?page=index.md" and v.get("state") == "ready")
    snap = snapshot(session, browser)
    record(f"{label} ../index.md の移動先", snap["title"] == "AI1stMD" and snap["sourceText"] == index_text,
           snap["href"])
    record(f"{label} ../index.md 原文リンク", snap["rawResolved"] == ORIGIN + base + "index.md",
           snap["rawResolved"])

    # --- history and reload ---------------------------------------------
    navigate(session, browser, page_url(base, "docs/guide.md"))
    click_text(session, browser, "次の文書")
    poll(session, browser, lambda v: v.get("href") == ORIGIN + base + "?page=docs/next.md" and v.get("state") == "ready")
    browser.evaluate(session, "history.back()")
    poll(session, browser, lambda v: v.get("href") == ORIGIN + base + "?page=docs/guide.md" and v.get("state") == "ready")
    back = snapshot(session, browser)
    record(f"{label} 戻る: タイトル・原文・原文リンク",
           back["title"] == "利用ガイド" and back["sourceText"] == guide_text and
           back["rawResolved"] == expected_guide,
           back["href"])
    browser.evaluate(session, "history.forward()")
    poll(session, browser, lambda v: v.get("href") == ORIGIN + base + "?page=docs/next.md" and v.get("state") == "ready")
    forward = snapshot(session, browser)
    record(f"{label} 進む: タイトル・原文・原文リンク",
           forward["title"] == "次の文書" and forward["sourceText"] == next_text and
           forward["rawResolved"] == ORIGIN + base + "docs/next.md",
           forward["href"])

    navigate(session, browser, page_url(base, "docs/guide.md"))
    before = snapshot(session, browser)
    browser.take_events("Page.loadEventFired")
    browser.call("Page.reload", {"ignoreCache": True}, session)
    wait_document(session, browser, page_url(base, "docs/guide.md"))
    state = browser.evaluate(session, WAIT_READY)
    after = snapshot(session, browser)
    record(f"{label} 再読み込み", state == "ready" and after["title"] == before["title"] and
           after["sourceText"] == before["sourceText"] and after["rawResolved"] == before["rawResolved"])

    # --- index.html base -------------------------------------------------
    reset_log()
    navigate(session, browser, ORIGIN + base + "index.html?page=docs/guide.md")
    snap = snapshot(session, browser)
    record(f"{label} index.html からの基点判定",
           snap["title"] == "利用ガイド" and snap["rawResolved"] == expected_guide,
           snap["rawResolved"])
    record(f"{label} index.html の文書取得", md_requests() == ["GET " + base + "docs/guide.md"],
           md_requests())
    record(f"{label} index.html から次へを押せる", click_text(session, browser, "次の文書") is True)
    canonical = poll(
        session,
        browser,
        lambda v: v.get("href") == ORIGIN + base + "?page=docs/next.md" and v.get("state") == "ready",
    )
    record(f"{label} index.html からの移動先が基点URL",
           canonical.get("href") == ORIGIN + base + "?page=docs/next.md", canonical)

    # --- invalid page values --------------------------------------------
    invalid = [
        ("empty", "", "?page="),
        ("duplicate", "a.md&page=b.md", "?page=a.md&page=b.md"),
        ("protocol-relative", "//example.org/a.md", "?page=//example.org/a.md"),
        ("dot-dot", "../x.md", "?page=../x.md"),
        ("encoded-dot", "%2e%2e/x.md", "?page=%2e%2e/x.md"),
        ("double-encoded", "%252e%252e/x.md", "?page=%252e%252e/x.md"),
        ("encoded-slash", "a%2Fb.md", "?page=a%2Fb.md"),
        ("encoded-backslash", "a%5Cb.md", "?page=a%5Cb.md"),
        ("bad-percent", "%ZZ.md", "?page=%ZZ.md"),
    ]
    for name, value, query in invalid:
        reset_log()
        try:
            state = navigate(session, browser, ORIGIN + base + query)
        except CDPError as error:
            record(f"{label} 不正 page {name}: 起動", False, str(error))
            continue
        snap = snapshot(session, browser)
        record(f"{label} 不正 page {name}: 案内",
               state == "ready" and snap["errorHidden"] is False and snap["errorText"] != "",
               snap["errorText"])
        record(f"{label} 不正 page {name}: トップの原文",
               snap["rawResolved"] == ORIGIN + base + "index.md" and
               snap["rawLabel"] == "トップの原文" and snap["altResolved"] is None)
        record(f"{label} 不正 page {name}: 文書取得0件", md_requests() == [], md_requests())
        record(f"{label} 不正 page {name}: トップ本文に置換しない",
               snap["articleText"].strip() == "", snap["articleText"][:60])

    # --- redirect --------------------------------------------------------
    reset_log()
    state = navigate(session, browser, page_url(base, "redirect.md"))
    snap = snapshot(session, browser)
    record(f"{label} 転送: エラー", state == "ready" and snap["errorHidden"] is False and
           snap["errorText"] != "", snap["errorText"])
    record(f"{label} 転送: 転送先を取得しない",
           request_count(base + "docs/next.md") == 0 and request_count(base + "redirect.md") == 1,
           log_lines()[-5:])


def press_enter(session, browser):
    browser.call(
        "Input.dispatchKeyEvent",
        {
            "type": "keyDown",
            "key": "Enter",
            "code": "Enter",
            "windowsVirtualKeyCode": 13,
            "nativeVirtualKeyCode": 13,
            "text": "\r",
            "unmodifiedText": "\r",
        },
        session,
    )
    browser.call(
        "Input.dispatchKeyEvent",
        {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13},
        session,
    )
    time.sleep(0.1)


def positions(snap):
    return {heading["id"]: heading["top"] for heading in snap["headings"]}


def body_links(snap):
    return [link for link in snap["links"] if not link["marker"]]


def toc_index(toc, anchor):
    """Position of `anchor` in the contents list, or None.

    The list holds level 2 and 3 headings only, while `headings` also holds the
    level 1 title, so a list position is never a heading position.
    """
    if not toc:
        return None
    for position, item in enumerate(toc["items"]):
        if item["fragment"] == "#" + anchor:
            return position
    return None


def current_flags(toc):
    """`aria-current` of every contents entry, in order."""
    return [item["current"] for item in toc["items"]] if toc else []


def current_at(toc, anchor):
    """`aria-current` of the entry for `anchor`, or None when it is missing."""
    position = toc_index(toc, anchor)
    if position is None:
        return None
    return current_flags(toc)[position]


def expected_flags(toc, anchor):
    """The flags the list must show when `anchor` is the current section.

    Only the chosen entry may carry `aria-current`, so every other entry is
    cleared; a missing entry returns None and the record fails instead of
    raising.
    """
    position = toc_index(toc, anchor)
    if position is None:
        return None
    return ["location" if index == position else None
            for index in range(len(current_flags(toc)))]


def at_top(snap, anchor, tolerance=40):
    """Whether the heading sits at the top of the viewport."""
    place = positions(snap).get(anchor)
    return place is not None and 0 <= place <= tolerance


def reached(snap, anchor, tolerance=40):
    """Whether the view really moved to the heading.

    A short document cannot scroll its last heading to the top, so a visible
    heading counts once the page has also reached its bottom edge. Long
    fixtures are checked with `at_top` instead.
    """
    if at_top(snap, anchor, tolerance):
        return True
    place = positions(snap).get(anchor)
    if place is None or place < 0:
        return False
    height = snap.get("viewportHeight") or 0
    total = snap.get("documentHeight") or 0
    return (0 <= place < height and total > 0 and
            (snap.get("scrollY") or 0) + height >= total - 1)


IMAGE_STATE = """
(() => {
  const image = document.querySelector("#document img");
  if (!image) return null;
  return {
    attr: image.getAttribute("src"),
    complete: image.complete,
    width: image.naturalWidth,
    height: Math.round(image.getBoundingClientRect().height)
  };
})()
"""


def image_state(session, browser):
    return browser.evaluate(session, IMAGE_STATE)


def wait_image(session, browser, loaded=True, timeout=15.0):
    """Wait for the first article image to finish, and report it.

    `loaded` requires bytes. A failed image is complete but has no natural
    width, so the failure case waits for completion only; either way the check
    runs after the layout has had a moment to settle.
    """
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            last = image_state(session, browser)
        except CDPError:
            last = None
        if last is not None and last.get("complete") and (
                not loaded or (last.get("width") or 0) > 0):
            time.sleep(0.3)
            return image_state(session, browser)
        time.sleep(0.05)
    return last


def navigate_drawn(session, browser, url, timeout=30.0):
    """Navigate and stop at the drawn article, not at the loaded images.

    The window load event waits for images, so a late image would hide the very
    state this phase has to check: the article is drawn while the images are
    still pending. Returns "ready" or the failure that the record reports.
    """
    browser.take_events("Page.loadEventFired")
    result = browser.call("Page.navigate", {"url": url}, session)
    if result.get("errorText"):
        raise CDPError("navigate: " + result["errorText"])
    drawn = wait_until(
        session,
        browser,
        'location.href === new URL(%s).href &&'
        ' document.documentElement.dataset.viewer === "ready"' % json.dumps(url),
        timeout,
    )
    return "ready" if drawn else "timeout"


# The jump to a shared heading, and a scroll driven from a test, are only
# comparable once the first placement is on screen. `navigate_drawn` stops at
# the drawn article, which can still be ahead of that frame: the browser's own
# fragment navigation runs later, so a scroll issued before it is not the
# reader's yet. These helpers read the placement over animation frames instead
# of sleeping, and report it rather than waiting longer than they are allowed.
PAINTED_HEADING = """
new Promise((resolve) => {
  const anchor = %s;
  const frames = %d;
  const limit = %d;
  const deadline = performance.now() + limit;
  const guard = setTimeout(() => resolve(null), limit + 1000);
  let lastTop = null;
  let lastY = null;
  let stable = 0;
  const sample = () => {
    const target = document.getElementById(anchor);
    if (target === null) {
      lastTop = null;
      lastY = null;
      stable = 0;
    } else {
      const top = Math.round(target.getBoundingClientRect().top);
      const y = Math.round(window.scrollY);
      const height = document.documentElement.clientHeight;
      const total = document.documentElement.scrollHeight;
      const placed = (top >= 0 && top <= %d) ||
        (top >= 0 && top < height && total > 0 && y + height >= total - 1);
      stable = placed && top === lastTop && y === lastY ? stable + 1 : 0;
      lastTop = top;
      lastY = y;
      if (stable >= frames) {
        clearTimeout(guard);
        return resolve({top: top, scrollY: y, frames: stable + 1});
      }
    }
    if (performance.now() > deadline) {
      clearTimeout(guard);
      return resolve(null);
    }
    requestAnimationFrame(sample);
  };
  requestAnimationFrame(sample);
})
"""

# Same tolerance as `at_top`: the viewer puts the heading one scroll margin from
# the top, and the browser's own jump to a fragment may land at the very top.
PAINTED_TOP = 40

# The position is read in the same task as the move, so a page that was not yet
# placed cannot pass by cancelling the scroll later.
SCROLL_TO_TOP = """
(() => {
  window.scrollTo(0, 0);
  return Math.round(window.scrollY);
})()
"""


def wait_painted_heading(session, browser, anchor, timeout=5.0, frames=2):
    """Wait until the initial jump to `anchor` is painted, and report it.

    A programmatic scroll is only the reader's once the page has stopped moving
    on its own. Until the jump has been painted for a whole animation frame, the
    browser's pending fragment navigation can still place the heading again
    after the scroll, which the viewer has to read as its own correction.
    Returns the placement seen on the last frame, or None when the heading
    never held still inside the viewport, so the caller records a failure.
    """
    limit = int(timeout * 1000)
    expression = PAINTED_HEADING % (json.dumps(anchor), frames, limit, PAINTED_TOP)
    try:
        return browser.evaluate(session, expression, timeout=timeout + 5.0)
    except CDPError:
        return None


def scroll_to_top(session, browser):
    """Move to the top and report where the page stands right after the move."""
    return browser.evaluate(session, SCROLL_TO_TOP)


def scroll_position(session, browser):
    return browser.evaluate(session, "Math.round(window.scrollY)")


def wait_scroll_still(session, browser, timeout=4.0):
    """Wait for a gesture's own scrolling to stop, and report where it ended."""
    deadline = time.time() + timeout
    previous = scroll_position(session, browser)
    while time.time() < deadline:
        time.sleep(0.15)
        current = scroll_position(session, browser)
        if current == previous:
            return current
        previous = current
    return previous


def wait_until(session, browser, expression, timeout=15.0):
    """Wait for a browser expression to become true, without hiding a timeout."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if browser.evaluate(session, expression, timeout=5.0) is True:
                return True
        except CDPError:
            pass
        time.sleep(0.05)
    return False


def wait_location(session, browser, url, ready=True, timeout=15.0):
    """Wait for the URL and, unless disabled, the rendered document."""
    expression = "location.href === new URL(%s).href" % json.dumps(url)
    if ready:
        expression += ' && document.documentElement.dataset.viewer === "ready"'
    return wait_until(session, browser, expression, timeout)


def wait_heading(session, browser, url, anchor, timeout=15.0):
    """Wait for the URL, the rendered document and the target heading."""
    expression = ("location.href === new URL(%s).href &&"
                  ' document.documentElement.dataset.viewer === "ready" &&'
                  " document.getElementById(%s) !== null") % (json.dumps(url),
                                                             json.dumps(anchor))
    return wait_until(session, browser, expression, timeout)


def check_anchors(session, browser):
    """Phase 4D: heading ids, the contents list and shared fragments.

    The viewport is pinned wide here so the initial state is the same on every
    machine; the phone case nests its own override. The ids of the guide and of
    the duplicate-heading fixture are kept apart, because a fragment only moves
    to a heading that the target document actually has.
    """
    docs = Path(ROOT) / "docs"
    guide_url = page_url("/", "docs/guide.md")
    anchors_url = page_url("/", "docs/anchors.md")
    home_url = ORIGIN + "/"

    browser.call(
        "Emulation.setDeviceMetricsOverride",
        {"width": 1024, "height": 800, "deviceScaleFactor": 1, "mobile": False},
        session,
    )
    try:
        # --- ids and the contents list ----------------------------------
        reset_log()
        state = navigate(session, browser, guide_url)
        snap = snapshot(session, browser)
        toc = snap["toc"]
        headings = snap["headings"]
        guide_ids = [heading["id"] for heading in headings]
        record("ページ内目次: 広い画面で始まる",
               snap["viewport"] >= 601, snap["viewport"])
        record("見出しID: 日本語見出しを含む6件",
               state == "ready" and
               [heading["tag"] for heading in headings] ==
               ["h1", "h2", "h2", "h2", "h2", "h2"],
               [heading["tag"] for heading in headings])
        record("見出しID: 決定的なASCIIのID",
               len(set(guide_ids)) == len(guide_ids) and
               all(re.fullmatch(r"h-[a-z0-9]+(-[a-z0-9]+)*", value) for value in guide_ids) and
               guide_ids[0] == "h-x5229-x7528-x30ac-x30a4-x30c9", guide_ids)
        record("ページ内目次: 広い画面で開き5件",
               toc is not None and toc["hidden"] is False and toc["open"] is True and
               tuple(item["text"] for item in toc["items"]) == TOC_LABELS, toc)
        record("ページ内目次: 見出しIDを指す",
               toc is not None and
               [item["fragment"] for item in toc["items"]] ==
               ["#" + value for value in guide_ids[1:]] and
               len(toc["items"]) == len(guide_ids) - 1,
               [item["fragment"] for item in toc["items"]] if toc else None)
        record("見出しリンク: 共有用の#リンク",
               all(heading["anchor"] is not None and
                   heading["anchor"]["fragment"] == "#" + heading["id"] and
                   heading["anchor"]["label"] ==
                   LANGUAGE_EXPECTED["ja"]["heading_link"]
                   for heading in headings),
               [heading["anchor"] for heading in headings][:2])
        record("ページ内目次: 見出しの原文を変えない",
               snap["sourceText"] == read(os.path.join(ROOT, "docs", "guide.md")))

        # --- same-document moves and the shared URL ----------------------
        long_table = guide_ids[LONG_TABLE + 1]
        reset_log()
        record("目次: 長い表を押せる",
               browser.evaluate(
                   session,
                   "(() => { const link = [...document.querySelectorAll('#toc a')]"
                   ".find(a => a.textContent.trim() === %s);"
                   " if (!link) return false; link.click(); return true; })()"
                   % json.dumps(TOC_LABELS[LONG_TABLE])) is True)
        moved = wait_location(session, browser, guide_url + "#" + long_table)
        snap = snapshot(session, browser)
        record("目次: 移動先のURLと位置",
               moved and snap["hash"] == "#" + long_table and
               reached(snap, long_table), (snap["hash"], positions(snap).get(long_table)))
        record("目次: 現在の項目を示す",
               expected_flags(snap["toc"], long_table) is not None and
               current_flags(snap["toc"]) == expected_flags(snap["toc"], long_table),
               current_flags(snap["toc"]))
        record("目次: 同一文書内の移動で再取得しない", md_requests() == [], md_requests())

        first = guide_ids[1]
        click = browser.evaluate(
            session,
            "(() => { const link = document.querySelector('#document h2 a.heading-anchor');"
            " if (!link) return null; link.click(); return link.getAttribute('href'); })()")
        moved = wait_location(session, browser, guide_url + "#" + first)
        snap = snapshot(session, browser)
        record("見出しリンク: 押すと共有URL",
               click == "#" + first and moved and snap["hash"] == "#" + first, (click,
                                                                              snap["hash"]))
        record("見出しリンク: 再取得しない", md_requests() == [], md_requests())

        browser.evaluate(session, "history.back()")
        moved = wait_location(session, browser, guide_url + "#" + long_table)
        snap = snapshot(session, browser)
        record("履歴: 戻るで前の見出し",
               moved and current_at(snap["toc"], long_table) == "location",
               current_flags(snap["toc"]))
        browser.evaluate(session, "history.back()")
        moved = wait_location(session, browser, guide_url)
        snap = snapshot(session, browser)
        record("履歴: 戻るで断片が消える",
               moved and snap["hash"] == "" and snap["toc"] is not None and
               all(item["current"] is None for item in snap["toc"]["items"]), snap["hash"])
        browser.evaluate(session, "history.forward()")
        moved = wait_location(session, browser, guide_url + "#" + long_table)
        record("履歴: 進むで見出しへ戻る",
               moved and snapshot(session, browser)["hash"] == "#" + long_table)

        # --- direct links, unknown ids and stray fragments ----------------
        # A same-document fragment change does not reload, so every "one fetch"
        # case below starts from another page.
        last = guide_ids[4]
        navigate(session, browser, home_url)
        reset_log()
        state = navigate(session, browser, guide_url + "#" + last)
        snap = snapshot(session, browser)
        record("直接リンク: 読み込み後に対象へ移動",
               state == "ready" and snap["hash"] == "#" + last and
               reached(snap, last), positions(snap).get(last))
        record("直接リンク: 現在の項目を示す",
               current_at(snap["toc"], last) == "location",
               current_flags(snap["toc"]))
        record("直接リンク: 文書取得は1回", md_requests() == ["GET /docs/guide.md"],
               md_requests())

        navigate(session, browser, home_url)
        reset_log()
        state = navigate(session, browser, guide_url + "#h-unknown")
        snap = snapshot(session, browser)
        record("未知のID: 本文は表示して移動しない",
               state == "ready" and snap["errorHidden"] is True and
               "相対リンク" in snap["articleText"] and snap["hash"] == "#h-unknown",
               snap["hash"])
        record("未知のID: 文書取得は1回", md_requests() == ["GET /docs/guide.md"],
               md_requests())

        navigate(session, browser, home_url)
        reset_log()
        state = navigate(session, browser, guide_url + "#%E6%97%A5%E6%9C%AC")
        snap = snapshot(session, browser)
        record("無効なID: 本文は表示して断片を無視",
               state == "ready" and snap["errorHidden"] is True and
               "相対リンク" in snap["articleText"] and snap["toc"] is not None and
               all(item["current"] is None for item in snap["toc"]["items"]),
               current_flags(snap["toc"]))

        # --- keyboard, source view and a phone ---------------------------
        navigate(session, browser, guide_url)
        keyboard = browser.evaluate(
            session,
            "(() => { const details = document.querySelector('#toc details');"
            " const link = document.querySelector('#toc a');"
            " if (!details || !link) return null; link.focus();"
            " return {open: details.open,"
            " focused: document.activeElement === link,"
            " fragment: link.getAttribute('href')}; })()")
        press_enter(session, browser)
        moved = wait_location(session, browser, guide_url + "#" + first)
        snap = snapshot(session, browser)
        record("キーボード: 目次から移動",
               keyboard is not None and keyboard["open"] is True and
               keyboard["focused"] is True and keyboard["fragment"] == "#" + first and
               moved and snap["hash"] == "#" + first,
               (keyboard, snap["hash"]))

        navigate(session, browser, guide_url)
        browser.evaluate(session, "document.getElementById('raw').click()")
        raw_shown = browser.evaluate(session, "document.getElementById('source').hidden === false")
        browser.evaluate(
            session,
            "(() => { const link = [...document.querySelectorAll('#toc a')]"
            ".find(a => a.textContent.trim() === %s);"
            " if (link) link.click(); return true; })()"
            % json.dumps(TOC_LABELS[1]))
        moved = wait_location(session, browser, guide_url + "#" + guide_ids[2])
        snap = snapshot(session, browser)
        record("原文切替: 目次から整形表示へ戻る",
               raw_shown is True and moved and snap["sourceHidden"] is True and
               snap["articleHidden"] is False and
               snap["hash"] == "#" + guide_ids[2], (raw_shown, snap["sourceHidden"]))

        browser.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 375, "height": 667, "deviceScaleFactor": 2, "mobile": True},
            session,
        )
        try:
            # The phone starts from a fresh load after the width is applied.
            reset_log()
            state = navigate(session, browser, guide_url)
            snap = snapshot(session, browser)
            record("モバイル幅: 目次は折りたたむ",
                   state == "ready" and snap["toc"] is not None and
                   snap["toc"]["hidden"] is False and snap["toc"]["open"] is False,
                   snap["toc"])
            record("モバイル幅: 見出しリンクは残る",
                   all(heading["anchor"] is not None for heading in snap["headings"]))
            browser.evaluate(session, "document.querySelector('#toc summary').click()")
            time.sleep(0.1)
            snap = snapshot(session, browser)
            record("モバイル幅: 目次を開ける",
                   snap["toc"] is not None and snap["toc"]["open"] is True,
                   snap["toc"]["open"] if snap["toc"] else None)
            record("モバイル幅: 横にはみ出さない",
                   snap["viewport"] == 375 and snap["bodyWidth"] <= 375, snap["bodyWidth"])
            reset_log()
            browser.evaluate(
                session,
                "(() => { const link = [...document.querySelectorAll('#toc a')]"
                ".find(a => a.textContent.trim() === %s);"
                " if (link) link.click(); return true; })()"
                % json.dumps(TOC_LABELS[LONG_TABLE]))
            moved = wait_location(session, browser, guide_url + "#" + long_table)
            snap = snapshot(session, browser)
            record("モバイル幅: 目次から移動",
                   moved and snap["hash"] == "#" + long_table and
                   reached(snap, long_table), positions(snap).get(long_table))
            record("モバイル幅: 移動で再取得しない", md_requests() == [], md_requests())
        finally:
            browser.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": 1024, "height": 800, "deviceScaleFactor": 1, "mobile": False},
                session,
            )

        # --- duplicate and symbol-only headings ---------------------------
        filler = "\n\n".join("詰め物の段落です。" for _ in range(30))
        body = (
            "# 見出しの重複\n\n"
            "## 同じ見出し\n\n" + filler + "\n\n"
            "## 同じ見出し\n\n" + filler + "\n\n"
            "## !!!\n\n記号だけの見出しです。\n")
        path = docs / "anchors.md"
        try:
            path.write_text(body, encoding="utf-8")
            state = navigate(session, browser, anchors_url)
            snap = snapshot(session, browser)
            doc_ids = [heading["id"] for heading in snap["headings"]]
            record("同名見出し: 連番で区別",
                   state == "ready" and len(set(doc_ids)) == len(doc_ids) and
                   doc_ids[1] != doc_ids[2] and doc_ids[2].endswith("-2") and
                   doc_ids[3] == "h-section", doc_ids)
            record("同名見出し: 目次も区別",
                   snap["toc"] is not None and
                   [item["text"] for item in snap["toc"]["items"]] ==
                   ["同じ見出し", "同じ見出し", "!!!"] and
                   [item["fragment"] for item in snap["toc"]["items"]] ==
                   ["#" + doc_ids[1], "#" + doc_ids[2], "#" + doc_ids[3]],
                   snap["toc"]["items"] if snap["toc"] else None)

            # A direct link to the second duplicate starts from another page,
            # so the article is fetched exactly once.
            navigate(session, browser, home_url)
            state = navigate(session, browser, anchors_url + "#" + doc_ids[2])
            snap = snapshot(session, browser)
            place = positions(snap)
            record("同名見出し: 共有URLは2番目へ移動",
                   state == "ready" and at_top(snap, doc_ids[2]) and
                   place.get(doc_ids[1], 0) < 0, place)

            body += (
                "\n[同じ節](#" + doc_ids[1] + ") と [文書名付き](./anchors.md#" + doc_ids[2] +
                ") と [ガイド](./guide.md#" + guide_ids[1] + ")\n"
                "\n未知 [壊れた断片](#top) と [日本語](#%E6%97%A5%E6%9C%AC)\n")
            path.write_text(body, encoding="utf-8")
            reset_log()
            state = navigate(session, browser, anchors_url)
            snap = snapshot(session, browser)
            record("断片リンク: 生成した断片だけリンク",
                   state == "ready" and
                   [link["text"] for link in body_links(snap)] ==
                   ["同じ節", "文書名付き", "ガイド"] and
                   "壊れた断片" in snap["articleText"] and "日本語" in snap["articleText"],
                   [link["text"] for link in snap["links"]])

            reset_log()
            click_text(session, browser, "同じ節")
            moved = wait_location(session, browser, anchors_url + "#" + doc_ids[1])
            snap = snapshot(session, browser)
            record("断片リンク: 同一文書内は再取得しない",
                   moved and snap["hash"] == "#" + doc_ids[1] and md_requests() == [],
                   md_requests())

            # R1: naming the open document must not turn the jump into a reload.
            reset_log()
            click_text(session, browser, "文書名付き")
            moved = wait_location(session, browser, anchors_url + "#" + doc_ids[2])
            snap = snapshot(session, browser)
            record("断片リンク: 文書名付きの同一文書は再取得しない",
                   moved and snap["hash"] == "#" + doc_ids[2] and
                   snap["search"] == "?page=docs/anchors.md" and md_requests() == [],
                   (snap["search"], md_requests()))

            reset_log()
            click_text(session, browser, "ガイド")
            moved = wait_heading(session, browser, guide_url + "#" + guide_ids[1],
                                 guide_ids[1])
            snap = snapshot(session, browser)
            record("断片リンク: 別文書は文書だけ取得",
                   moved and md_requests() == ["GET /docs/guide.md"], md_requests())
            record("断片リンク: 別文書の見出しへ移動",
                   moved and snap["hash"] == "#" + guide_ids[1] and
                   snap["title"] == "利用ガイド" and reached(snap, guide_ids[1]),
                   (snap["title"], positions(snap).get(guide_ids[1])))
            browser.evaluate(session, "history.back()")
            moved = wait_location(session, browser, anchors_url + "#" + doc_ids[2])
            snap = snapshot(session, browser)
            record("断片リンク: 戻るで元の文書",
                   moved and snap["title"] == "見出しの重複",
                   (snap["title"], snap["hash"]))
        finally:
            path.unlink(missing_ok=True)
    finally:
        browser.call("Emulation.clearDeviceMetricsOverride", {}, session)


def check_review(session, browser):
    docs = Path(ROOT) / "project" / "docs"

    def load(name, content=None):
        if content is not None:
            (docs / name).write_bytes(content)
        navigate(session, browser, page_url("/project/", "docs/" + name))
        return snapshot(session, browser)

    reset_log()
    cases = ["%2e", "%2E%2e", ".%2e", "%2e."]
    body = "\n\n".join(
        f"[link{i}]({part}/index.md) ![alt{i}]({part}/assets/flow.svg)"
        for i, part in enumerate(cases)
    )
    snap = load("dots.md", body.encode())
    record("符号化ドット: 文字と代替テキストのみ",
           not snap["links"] and not snap["images"] and
           all(f"link{i} alt{i}" in snap["articleText"] for i in range(len(cases))))
    record("符号化ドット: 画像要求なし", not any(x.endswith(".svg") for x in log_lines()))

    token = "X" * 120
    for name, text, scroll in [
        ("paragraph", token, None),
        ("heading", "# " + token, None),
        ("url", "<https://example.org/" + token + ">", None),
        ("inline", "`" + token + "`", None),
        ("table", "| heading |\n| --- |\n| " + token + " |", "tableWrap"),
        ("code", "    " + token, "pre"),
    ]:
        snap = load(name + ".md", text.encode())
        scale = browser.evaluate(session, "visualViewport.scale")
        record(name + " 375px", token in snap["articleText"] and scale == 1 and
               snap["viewport"] == 375 and snap["bodyWidth"] <= 375 and
               (name != "url" or len(snap["links"]) == 1), snap["bodyWidth"])
        if scroll:
            box = snap[scroll]
            record(name + " 内部スクロール", box and box["overflowX"] == "auto" and
                   box["scrollWidth"] > box["clientWidth"], box)

    for name, data, message in [
        ("missing.md", None, "404"),
        ("large.md", b"x" * 1048580, "大きすぎ"),
        ("invalid.md", b"\xff", "UTF-8"),
        ("gzip-over.md", b"x" * 1048580, "大きすぎ"),
    ]:
        snap = load(name, data)
        record(name + " 原文", message in snap["errorText"] and
               snap["rawResolved"] == snap["altResolved"] == ORIGIN + "/project/docs/" + name)
    snap = load("gzip-ok.md", b"# gzip\n" + b" " * (1048576 - 7))
    record("圧縮後のみ上限超過", snap["errorHidden"] and snap["title"] == "gzip")

    browser.call("Emulation.setScriptExecutionDisabled", {"value": True}, session)
    browser.take_events("Page.loadEventFired")
    browser.navigate(session, page_url("/project/", "docs/guide.md"))
    browser.call("Emulation.setScriptExecutionDisabled", {"value": False}, session)
    snap = snapshot(session, browser)
    record("JS無効", snap["rawLabel"] == "トップの原文" and
           snap["rawResolved"] == ORIGIN + "/project/index.md" and snap["altResolved"] is None
           and not snap.get("state"))

    browser.call("Page.navigate", {"url": ORIGIN + "/slow/"}, session)
    wait_document(session, browser, ORIGIN + "/slow/")
    time.sleep(8.5)
    snap = snapshot(session, browser)
    record("WASM遅延中", snap["state"] == "starting" and snap["errorHidden"])
    record("WASM遅延後", browser.evaluate(session, WAIT_READY) == "ready" and
           snapshot(session, browser)["articleText"].strip() != "")

    check_startup_timeout(session, browser)


def check_startup_timeout(session, browser):
    reset_log()
    state = navigate(session, browser, ORIGIN + "/stalled/")
    snap = snapshot(session, browser)
    record("WASM初期化期限: readyで案内",
           state == "ready" and not snap["errorHidden"] and
           all(token in snap["errorText"] for token in ("起動", "index.md", "llms.txt")),
           snap["errorText"])
    record("WASM初期化期限: 本文を残さない", snap["articleText"].strip() == "",
           snap["articleText"][:80])
    record("WASM初期化期限: 原文と目次のリンク",
           snap["rawResolved"] == ORIGIN + "/stalled/index.md" and
           snap["llmsResolved"] == ORIGIN + "/stalled/llms.txt",
           (snap["rawResolved"], snap["llmsResolved"]))
    record("WASM初期化期限: 本文取得0件", md_requests() == [], md_requests())

    deadline = time.time() + 10
    while time.time() < deadline and not response_finished("/stalled/viewer/ai1stmd_bg.wasm"):
        time.sleep(0.05)
    record("WASM初期化期限: 遅延応答を受信",
           response_finished("/stalled/viewer/ai1stmd_bg.wasm"), log_lines()[-5:])
    time.sleep(0.5)
    late = snapshot(session, browser)
    record("WASM遅延応答後: 案内を維持",
           late["state"] == "ready" and not late["errorHidden"] and
           late["errorText"] == snap["errorText"] and late["articleText"].strip() == "",
           late["errorText"])
    record("WASM遅延応答後: runを呼ばず本文取得0件", md_requests() == [], md_requests())


def check_index_cases(session, browser):
    """The list follows the index rules and never breaks the article."""
    index = Path(ROOT) / "project" / "llms.txt"
    original = index.read_bytes()

    def load(content=None):
        if content is None:
            index.unlink(missing_ok=True)
        else:
            index.write_bytes(content)
        navigate(session, browser, page_url("/project/", "docs/guide.md"))
        return wait_documents(session, browser, timeout=2.0), snapshot(session, browser)

    try:
        documents, snap = load(None)
        record("目次なし(404): 一覧を隠す", documents is None and snap["errorHidden"],
               snap["documents"])
        record("目次なし(404): 本文と原文は表示",
               snap["title"] == "利用ガイド" and
               snap["rawResolved"] == ORIGIN + "/project/docs/guide.md", snap["title"])

        for name, content in [
            ("空", b""),
            ("節なし", "## Notes\n\n- [Home](./index.md)\n".encode()),
            ("不正UTF-8", b"## Documents\n\n- [Home](./index.md)\n\xff"),
            ("上限超過", b"## Documents\n\n- [Home](./index.md)\n" + b"x" * (70 * 1024)),
        ]:
            documents, snap = load(content)
            record("目次" + name + ": 一覧を隠す",
                   documents is None and snap["errorHidden"] and
                   snap["articleText"].strip() != "", snap["documents"])

        mixed = (
            "## Documents\n\n"
            "- [トップ](./index.md)\n"
            "- [外部](https://example.org/a.md)\n"
            "- [重複](./index.md)\n"
            "- [概要](docs/overview.md)\n"
            "- [スタイル](style.css)\n"
            "- [断片](docs/guide.md#top)\n"
            "- [案内](docs/guide.md)\n"
        ).encode()
        documents, snap = load(mixed)
        record("目次に無効リンク混在: 有効分だけ記載順",
               documents is not None and
               [item["text"] for item in documents["items"]] == ["トップ", "概要", "案内"],
               documents["items"] if documents else None)
        record("目次に無効リンク混在: 外部と重複を除外",
               documents is not None and
               all("example.org" not in (item["resolved"] or "")
                   for item in documents["items"]) and
               sum(1 for item in documents["items"] if item["resolved"] ==
                   ORIGIN + "/project/?page=index.md") == 1,
               documents["items"] if documents else None)
    finally:
        index.write_bytes(original)


def check_index_delay(session, browser):
    """A slow index arrives after the article and never delays it."""
    reset_log()
    state = navigate(session, browser, page_url("/slownav/", "docs/guide.md"))
    fast = snapshot(session, browser)
    record("目次遅延: 本文は先に表示",
           state == "ready" and "相対リンク" in fast["articleText"] and fast["errorHidden"],
           (state, fast["title"]))
    record("目次遅延: 一覧はまだ隠す", fast["documents"] is None, fast["documents"])
    documents = wait_documents(session, browser, timeout=15.0)
    record("目次遅延: 到着後に一覧を表示",
           documents is not None and len(documents["items"]) == 4, documents)
    record("目次遅延: 追加の文書取得なし",
           md_requests() == ["GET /slownav/docs/guide.md"], md_requests())


def check_slow_images(session, browser):
    """Phase 4D修正（R4）: a late image must not move the shared heading.

    The article is drawn before its images have a height, so an image above the
    target moves the heading down after the first jump. The viewer repeats the
    jump while the reader leaves the page alone, and never takes the page back
    once the reader has moved it. Both reader moves start from the painted
    heading: a scroll driven before the first jump is on screen would race the
    placement and could never show which of the two moved the page.
    """
    guide = page_url("/slowimg/", "docs/guide.md")
    home = ORIGIN + "/"
    browser.call(
        "Emulation.setDeviceMetricsOverride",
        {"width": 1024, "height": 800, "deviceScaleFactor": 1, "mobile": False},
        session,
    )
    try:
        navigate(session, browser, guide)
        ids = [heading["id"] for heading in snapshot(session, browser)["headings"]]
        target = ids[4]

        # --- the shared URL is corrected once the image settles ----------
        navigate(session, browser, home)
        reset_log()
        state = navigate_drawn(session, browser, guide + "#" + target)
        early = snapshot(session, browser)
        pending = image_state(session, browser)
        image = wait_image(session, browser)
        settled = snapshot(session, browser)
        record("遅延画像: 直リンクは本文を待たせない",
               state == "ready" and "相対リンク" in early["articleText"] and
               early["errorHidden"] is True and pending is not None and
               pending["complete"] is False, (state, early["title"], pending))
        record("遅延画像: 画像は本文の後に読み込む",
               image is not None and image["complete"] is True and
               image["width"] > 0, image)
        record("遅延画像: 画像の分だけ本文が伸びる",
               settled["documentHeight"] > early["documentHeight"],
               (early["documentHeight"], settled["documentHeight"]))
        record("遅延画像: 読み込み後の見出し位置",
               reached(settled, target),
               (positions(settled).get(target), settled["scrollY"],
                settled["viewportHeight"], settled["documentHeight"]))
        record("遅延画像: 文書取得は1回",
               md_requests() == ["GET /slowimg/docs/guide.md"], md_requests())

        # --- a programmatic scroll is the reader's too --------------------
        # The drawn article is not yet the placed heading: the jump and the
        # browser's own fragment navigation can still be ahead, and a scroll
        # made then looks like the page placing the heading, so the viewer keeps
        # following and takes the position back once the image settles.
        navigate(session, browser, home)
        reset_log()
        state = navigate_drawn(session, browser, guide + "#" + target)
        painted = wait_painted_heading(session, browser, target)
        placed = snapshot(session, browser)
        pending = image_state(session, browser)
        immediate = scroll_to_top(session, browser)
        time.sleep(0.2)
        scrolled = scroll_position(session, browser)
        image = wait_image(session, browser)
        time.sleep(0.3)
        after = snapshot(session, browser)
        record("遅延画像: 操作時点では画像は未読み込み",
               state == "ready" and pending is not None and
               pending["complete"] is False, pending)
        record("遅延画像: スクロール後に戻さない",
               painted is not None and placed["scrollY"] > 0 and
               immediate == 0 and scrolled == 0 and after["scrollY"] == scrolled and
               after["documentHeight"] > placed["documentHeight"],
               (painted, placed["scrollY"], immediate, scrolled, after["scrollY"],
                placed["documentHeight"], after["documentHeight"]))

        # --- a wheel gesture is the reader's own move ---------------------
        # The shared heading is already at the bottom of the page, so the
        # gesture has to go up: a negative yDistance would try to move further
        # down, where there is nothing left to scroll, and could not show
        # whether the page was held or taken back.
        navigate(session, browser, home)
        state = navigate_drawn(session, browser, guide + "#" + target)
        painted = wait_painted_heading(session, browser, target)
        placed = scroll_position(session, browser)
        bottom = snapshot(session, browser)
        pending = image_state(session, browser)
        browser.call(
            "Input.synthesizeScrollGesture",
            {"x": 512, "y": 400, "xDistance": 0, "yDistance": 400,
             "speed": 2000, "gestureSourceType": "mouse"},
            session,
        )
        wheeled = wait_scroll_still(session, browser)
        image = wait_image(session, browser)
        time.sleep(0.3)
        after = snapshot(session, browser)
        held = scroll_position(session, browser)
        record("遅延画像: ホイール時点では画像は未読み込み",
               state == "ready" and pending is not None and
               pending["complete"] is False, pending)
        at_bottom = (bottom["scrollY"] + bottom["viewportHeight"] >=
                     bottom["documentHeight"] - 1)
        record("遅延画像: ホイールは上へ動く",
               painted is not None and placed > 0 and at_bottom and wheeled < placed,
               (placed, wheeled, bottom["scrollY"], bottom["viewportHeight"],
                bottom["documentHeight"]))
        record("遅延画像: ホイールの位置を保つ",
               state == "ready" and painted is not None and placed > 0 and
               wheeled < placed and
               held == wheeled and image is not None and
               image["complete"] is True and image["width"] > 0 and
               after["documentHeight"] > bottom["documentHeight"],
               (placed, wheeled, held, after["documentHeight"],
                bottom["documentHeight"]))
    finally:
        browser.call("Emulation.clearDeviceMetricsOverride", {}, session)


def check_broken_image(session, browser):
    """Phase 4D修正（R4）: a failed image keeps the article usable.

    The failure listener runs the same correction, so the page must stay ready
    and the shared heading must still be reached without an exception.
    """
    page = Path(ROOT) / "project" / "docs" / "brokenimage.md"
    page.write_bytes(
        (
            "# 画像の失敗\n\n"
            "![読み込めない画像](../assets/missing.svg)\n\n" +
            "".join(f"節の前の本文{index}です。\n\n" for index in range(1, 21)) +
            "".join(f"## 節{index}\n\n本文{index}です。\n\n" for index in range(1, 6))
        ).encode()
    )
    url = page_url("/project/", "docs/brokenimage.md")
    browser.call(
        "Emulation.setDeviceMetricsOverride",
        {"width": 1024, "height": 800, "deviceScaleFactor": 1, "mobile": False},
        session,
    )
    try:
        navigate(session, browser, url)
        ids = [heading["id"] for heading in snapshot(session, browser)["headings"]]
        target = ids[4]
        navigate(session, browser, ORIGIN + "/")
        reset_log()
        browser.take_events("Runtime.exceptionThrown")
        state = navigate_drawn(session, browser, url + "#" + target)
        image = wait_image(session, browser, loaded=False)
        settled = snapshot(session, browser)
        thrown = browser.take_events("Runtime.exceptionThrown")
        record("画像失敗: 本文は使える",
               state == "ready" and settled["errorHidden"] is True and
               settled["articleHidden"] is False and "本文1です。" in settled["articleText"],
               (state, settled["errorText"]))
        record("画像失敗: 画像の読み込みを終える",
               image is not None and image["complete"] is True and image["width"] == 0, image)
        record("画像失敗: 例外を出さない", thrown == [], thrown)
        record("画像失敗: 見出しへ移動", reached(settled, target),
               (positions(settled).get(target), settled["scrollY"],
                settled["documentHeight"]))
        record("画像失敗: 文書取得は1回",
               md_requests() == ["GET /project/docs/brokenimage.md"], md_requests())
    finally:
        browser.call("Emulation.clearDeviceMetricsOverride", {}, session)


def main():
    global PORT, ORIGIN
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", type=Path, default=HERE.parents[1] / "site")
    site = parser.parse_args().site
    shutil.copytree(site, ROOT)
    shutil.copytree(site, Path(ROOT) / "project")
    shutil.copytree(site, Path(ROOT) / "slow")
    shutil.copytree(site, Path(ROOT) / "stalled")
    shutil.copytree(site, Path(ROOT) / "slownav")
    shutil.copytree(site, Path(ROOT) / "slowimg")
    broken = Path(ROOT) / "missing-wasm"
    shutil.copytree(site, broken)
    (broken / "viewer/ai1stmd_bg.wasm").unlink()

    def run_checks(browser):
        """Every check, so main() can guard Chrome and the server around it.

        The checks stay nested so their indentation does not move: main()
        closes Chrome in the inner finally and stops the server exactly once in
        the outer one, which also covers a startup that failed and a Chrome
        that never started.
        """
        check_direct_fetches("/", os.path.join(ROOT))
        check_direct_fetches("/project/", os.path.join(ROOT, "project"))

        session = browser.open_page()
        check_base(session, browser, "/", os.path.join(ROOT))
        check_base(session, browser, "/project/", os.path.join(ROOT, "project"))

        # --- narrow viewport and keyboard -------------------------------
        browser.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 375, "height": 667, "deviceScaleFactor": 3, "mobile": True},
            session,
        )
        state = navigate(session, browser, page_url("/project/", "docs/guide.md"))
        snap = snapshot(session, browser)
        record("モバイル幅: 本文が画面内", snap["bodyWidth"] <= 375 and snap["viewport"] == 375,
               f"body={snap['bodyWidth']} viewport={snap['viewport']}")
        record("モバイル幅: 表は内部スクロール",
               snap["tableWrap"] is not None and snap["tableWrap"]["overflowX"] == "auto",
               snap["tableWrap"])
        record("モバイル幅: コードは内部スクロール",
               snap["pre"] is not None and snap["pre"]["overflowX"] == "auto" and
               snap["pre"]["scrollWidth"] > snap["pre"]["clientWidth"], snap["pre"])
        documents = wait_documents(session, browser)
        record("モバイル幅: 文書一覧は折りたたむ",
               documents is not None and documents["hidden"] is False and
               documents["open"] is False, documents)
        record("モバイル幅: 文書一覧の表示名",
               documents is not None and
               documents["summary"] == LANGUAGE_EXPECTED["ja"]["documents"], documents)

        browser.evaluate(session, "document.getElementById('raw').focus()")
        browser.call(
            "Input.dispatchKeyEvent",
            {
                "type": "keyDown",
                "key": "Enter",
                "code": "Enter",
                "windowsVirtualKeyCode": 13,
                "nativeVirtualKeyCode": 13,
                "text": "\r",
                "unmodifiedText": "\r",
            },
            session,
        )
        browser.call(
            "Input.dispatchKeyEvent",
            {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13},
            session,
        )
        time.sleep(0.1)
        keys = browser.evaluate(
            session,
            "({rawShown: !document.getElementById('source').hidden, active: document.activeElement.id})",
        )
        record("キーボード: 原文へ切替", keys["rawShown"] is True, keys)
        browser.evaluate(session, "document.getElementById('rendered').focus()")
        browser.call(
            "Input.dispatchKeyEvent",
            {
                "type": "keyDown",
                "key": "Enter",
                "code": "Enter",
                "windowsVirtualKeyCode": 13,
                "nativeVirtualKeyCode": 13,
                "text": "\r",
                "unmodifiedText": "\r",
            },
            session,
        )
        browser.call(
            "Input.dispatchKeyEvent",
            {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13},
            session,
        )
        time.sleep(0.1)
        keys = browser.evaluate(
            session,
            "({renderedShown: !document.getElementById('document').hidden})",
        )
        record("キーボード: 整形表示へ戻る", keys["renderedShown"] is True, keys)
        check_review(session, browser)
        check_anchors(session, browser)
        check_failures(session, browser)
        check_slow_images(session, browser)
        check_broken_image(session, browser)
        browser.call("Emulation.clearDeviceMetricsOverride", {}, session)
        check_index_cases(session, browser)
        check_index_delay(session, browser)

        # --- content-only and CSS-only updates --------------------------
        project = os.path.join(ROOT, "project")
        guide_path = os.path.join(project, "docs", "guide.md")
        original_guide = read(guide_path)
        with open(guide_path, "a", encoding="utf-8") as handle:
            handle.write("\n\n## 更新確認\n\n本文だけを更新しました。\n")
        state = navigate(session, browser, page_url("/project/", "docs/guide.md"))
        updated = snapshot(session, browser)
        record("本文のみ更新: 表示に反映",
               state == "ready" and "本文だけを更新しました。" in updated["articleText"] and
               "本文だけを更新しました。" in updated["sourceText"], updated["title"])
        record("本文のみ更新: タイトルと原文リンクは不変",
               updated["title"] == "利用ガイド" and
               updated["rawResolved"] == ORIGIN + "/project/docs/guide.md")

        css_path = os.path.join(project, "style.css")
        original_css = read(css_path)
        with open(css_path, "a", encoding="utf-8") as handle:
            handle.write("\n:root { --accent: #123456; }\n")
        state = navigate(session, browser, page_url("/project/", "docs/guide.md"))
        restyled = snapshot(session, browser)
        color = browser.evaluate(
            session,
            "getComputedStyle(document.getElementById('raw-link')).color",
        )
        record("CSSのみ更新: 見た目に反映", state == "ready" and color == "rgb(18, 52, 86)", color)
        record("CSSのみ更新: 本文と原文は不変",
               restyled["sourceText"] == updated["sourceText"] and
               restyled["articleText"] == updated["articleText"] and
               restyled["rawResolved"] == updated["rawResolved"])
        with open(guide_path, "w", encoding="utf-8") as handle:
            handle.write(original_guide)
        with open(css_path, "w", encoding="utf-8") as handle:
            handle.write(original_css)

    server = server_control.start(ROOT, LOG, DIAGNOSTICS)
    try:
        server_control.wait_ready(server)
        PORT = server.port
        ORIGIN = server.origin
        print(f"static server {ORIGIN} (pid {server.pid})")
        browser = Browser(os.path.join(BASE, "profile-main"))
        try:
            run_checks(browser)
        finally:
            browser.close()
    finally:
        server_control.stop(server)
    failed = [item for item in results if not item["ok"]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    if failed:
        print("FAILED:")
        for item in failed:
            print(" - " + item["name"] + " | " + str(item["detail"]))
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except server_control.StartupError as error:
        print(f"error: comprehensive check failed: {error}", file=sys.stderr)
        sys.exit(1)
