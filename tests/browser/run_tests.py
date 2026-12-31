import argparse
import json
import os
import shutil
import subprocess
import sys
import time

from pathlib import Path
import tempfile
from cdp import Browser, CDPError

HERE = Path(__file__).resolve().parent
workspace = tempfile.TemporaryDirectory()
BASE = workspace.name
ROOT = os.path.join(BASE, "root")
LOG = os.path.join(BASE, "requests.log")
PORT = 18741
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
      rel: a.getAttribute("rel")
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
    viewport: innerWidth
  };
})()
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", type=Path, default=HERE.parents[1] / "site")
    site = parser.parse_args().site
    shutil.copytree(site, ROOT)
    shutil.copytree(site, Path(ROOT) / "project")
    shutil.copytree(site, Path(ROOT) / "slow")
    shutil.copytree(site, Path(ROOT) / "stalled")
    broken = Path(ROOT) / "missing-wasm"
    shutil.copytree(site, broken)
    (broken / "viewer/ai1stmd_bg.wasm").unlink()
    server = subprocess.Popen(
        [sys.executable, str(HERE / "server.py"), ROOT, LOG, str(PORT)],
        stdout=subprocess.DEVNULL,

    )
    time.sleep(0.6)
    if server.poll() is not None:
        raise RuntimeError("Test server failed to start")
    browser = Browser(os.path.join(BASE, "profile-main"))
    try:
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
        check_failures(session, browser)
        browser.call("Emulation.clearDeviceMetricsOverride", {}, session)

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
    finally:
        browser.close()
        server.terminate()
        server.wait(timeout=5)
    failed = [item for item in results if not item["ok"]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    if failed:
        print("FAILED:")
        for item in failed:
            print(" - " + item["name"] + " | " + str(item["detail"]))
        sys.exit(1)


if __name__ == "__main__":
    main()
