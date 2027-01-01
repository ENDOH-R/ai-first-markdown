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

Phase 5A adds the search over the same entries: its labels must be in the
archive's language, a blank input must not fetch anything, a match must come
from the document's own text, and a result must open the page it names.

Phase 5B adds the theme select and the per-block copy button. Labels and
options follow the archive's language, `auto` tracks the OS colour scheme
while the two overrides win over it, the choice survives a reload under the
one stored key, and a code block reaches the clipboard only through its own
click, with a selected-text fallback when the write is refused. The
clipboard is stubbed for the whole run, so no check reaches the real one.

Phase 5C replaces the deployment with a fictional desk-lamp manual. The list
entry for the Japanese file name is clicked, the search must read only the
listed files once each, and a heading URL shared from its real href must show a
one-line edit after a reload in the article, the source pane and a plain HTTP
GET, while the old search text stops matching and the new one matches.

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
import urllib.request
from urllib.parse import quote, unquote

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

# Phase 5B: one multi-line block with a tab and a blank line. The copy check
# compares the clipboard argument with this text exactly.
CODE_DOC = "docs/code.md"
CODE_SOURCE = (
    "fn main() {\n"
    "\tlet value = 1;\n"
    "\n"
    '    println!("{}", value);\n'
    "}\n"
)
CODE_BODY = "# コード\n\n```rust\n" + CODE_SOURCE + "```\n"

# Phase 5C: a fictional desk lamp manual. The same three listed files exist in
# both deployments; `docs/extra.md` is deliberately absent from llms.txt. Each
# archive gets its own language, while the setup file keeps a Japanese name in
# both so the list click still exercises the encoded file name.
MANUAL_INDEX = "index.md"
MANUAL_LLMS = "llms.txt"
SETUP_DOC = "docs/操作手順.md"
CARE_DOC = "docs/care.md"
EXTRA_DOC = "docs/extra.md"

MANUAL = {
    "ja": {
        "index": (
            "# ひかりデスクランプ LD-100\n\n"
            "架空の製品「ひかりデスクランプ LD-100」の取扱説明書です。\n"
            "本文は Markdown をそのまま配信し、ブラウザでは同じ原文を整形して表示します。\n\n"
            "## 安全上のご注意\n\n"
            "- 点灯中はランプヘッドが熱くなります。布などをかぶせないでください。\n"
            "- 定格は AC 100V、消費電力は 8W です。\n\n"
            "## 内容\n\n"
            "- [設置と点灯](./docs/操作手順.md)\n"
            "- [お手入れと保管](./docs/care.md)\n"
        ),
        "llms": (
            "# ひかりデスクランプ LD-100\n\n"
            "> 架空のデスクランプの取扱説明書。設置、お手入れ、保管の手順をまとめています。\n\n"
            "## Documents\n\n"
            "- [トップ](./index.md): 安全上のご注意と定格\n"
            "- [設置](./docs/操作手順.md): 箱から出して点灯するまでの手順\n"
            "- [お手入れ](./docs/care.md): レンズの拭き方と保管のしかた\n\n"
            "## Notes\n\n"
            "- この文書は表示確認用の架空の製品マニュアルです。\n"
        ),
        "setup": (
            "# 設置と点灯\n\n"
            "## 箱から出す\n\n"
            "1. 箱を平らな机の上に置き、梱包材を静かに取り外します。\n"
            "2. ランプ本体、ACアダプター、取扱説明書の3点がそろっているか確認します。\n\n"
            "## 電源をつなぐ\n\n"
            "1. ACアダプターを本体背面の差込口に差し込みます。\n"
            "2. 電源プラグを家庭用コンセントに差し込みます。\n\n"
            "## 点灯する\n\n"
            "スタンド上部の丸いボタンを一度押すと点灯し、もう一度押すと消灯します。\n"
        ),
        "care": (
            "# お手入れと保管\n\n"
            "## 毎日のお手入れ\n\n"
            "### レンズを拭く\n\n"
            "1. 電源を切り、ランプヘッドが十分に冷めるまで待ちます。\n"
            "2. 乾いた柔らかい布でレンズを円を描くように拭きます。\n"
            "3. 汚れが落ちないときは、ぬるま湯で湿らせた布をよく絞ってから拭きます。\n"
            "4. 仕上げに乾いた布で、水分を残さず拭き取ります。\n\n"
            "## 保管\n\n"
            "直射日光と湿気を避け、付属の箱に入れて保管してください。\n"
        ),
        "extra": (
            "# 保証と修理\n\n"
            "この文書はAI向け目次に載せていないため、一覧にも検索にも現れません。\n\n"
            "保証期間は購入日から1年間です。修理は販売店にご相談ください。\n"
        ),
        "labels": ("トップ", "設置", "お手入れ"),
        "setup_marker": "電源をつなぐ",
        "care_marker": "レンズを拭く",
        "care_heading": "毎日のお手入れ",
        "old_line": "2. 乾いた柔らかい布でレンズを円を描くように拭きます。",
        "new_line": "2. 乾いた柔らかい布でレンズを一定方向に拭きます。",
        "old_query": "円を描くように拭きます",
        "new_query": "一定方向に拭きます",
    },
    "en": {
        "index": (
            "# Hikari Desk Lamp LD-100\n\n"
            "This is the manual for the fictional Hikari Desk Lamp LD-100.\n"
            "The text ships as Markdown, and the browser renders that same source.\n\n"
            "## Safety notes\n\n"
            "- The lamp head becomes hot while the lamp is on. Never cover it with cloth.\n"
            "- The rating is AC 100 V and 8 W.\n\n"
            "## Contents\n\n"
            "- [Setup and switching on](./docs/操作手順.md)\n"
            "- [Care and storage](./docs/care.md)\n"
        ),
        "llms": (
            "# Hikari Desk Lamp LD-100\n\n"
            "> Manual for a fictional desk lamp: setup, everyday care and storage.\n\n"
            "## Documents\n\n"
            "- [Home](./index.md): Safety notes and rating\n"
            "- [Setup](./docs/操作手順.md): Unpacking and switching the lamp on\n"
            "- [Care](./docs/care.md): Cleaning the lens and storing the lamp\n\n"
            "## Notes\n\n"
            "- This is a fictional product manual used to check rendering.\n"
        ),
        "setup": (
            "# Setup and switching on\n\n"
            "## Unpacking\n\n"
            "1. Place the box on a flat desk and lift out the packing material.\n"
            "2. Check that the lamp, the AC adapter and this manual are all in the box.\n\n"
            "## Connecting power\n\n"
            "1. Plug the AC adapter into the socket on the back of the lamp.\n"
            "2. Plug the power cord into a household outlet.\n\n"
            "## Switching on\n\n"
            "Press the round button on top of the stand once to switch the lamp on, "
            "and press it again to switch it off.\n"
        ),
        "care": (
            "# Care and storage\n\n"
            "## Everyday care\n\n"
            "### Cleaning the lens\n\n"
            "1. Switch the lamp off and wait until the lamp head has cooled.\n"
            "2. Wipe the lens with a dry, soft cloth in small circles.\n"
            "3. If dirt remains, wipe it with a cloth dampened with warm water and "
            "wrung out well.\n"
            "4. Finish with a dry cloth so that no moisture is left behind.\n\n"
            "## Storage\n\n"
            "Keep the lamp out of direct sunlight and damp places, and store it in its box.\n"
        ),
        "extra": (
            "# Warranty and repairs\n\n"
            "This page is not named in the AI index, so it appears in neither the list "
            "nor a search.\n\n"
            "The warranty runs for one year from the date of purchase. Contact the shop "
            "where you bought the lamp for repairs.\n"
        ),
        "labels": ("Home", "Setup", "Care"),
        "setup_marker": "Connecting power",
        "care_marker": "Cleaning the lens",
        "care_heading": "Everyday care",
        "old_line": "2. Wipe the lens with a dry, soft cloth in small circles.",
        "new_line": "2. Wipe the lens with a dry, soft cloth in long even strokes.",
        "old_query": "in small circles",
        "new_query": "long even strokes",
    },
}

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
        # Phase 5A: the search UI is built by the viewer, so its labels come
        # from the same localization table as the rest of the page.
        "search": {
            "label": "文書を検索",
            "placeholder": "文書名や本文を検索",
            "clear": "検索を中止",
            "results": "検索結果",
            "empty": "文字を入力すると、一覧にある文書の名前と本文から探します。",
            "none": "一致する文書はありません。",
            "title_query": "GUIDE",
            "title_expected": "Guide",
            "body_query": "相対リンク",
            "body_expect": "相対リンク",
            "truncated": "AI向け目次が上限",
            "failed": "件の文書を取得できなかったため",
            "bytes_truncated": "本文の読み込みが上限",
        },
        "theme": {
            "label": "テーマ",
            "options": (("auto", "自動"), ("light", "ライト"), ("dark", "ダーク")),
            "copy": "コピー",
            "copied": "コピーしました",
            "manual": "手動で選択してください",
        },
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
        "search": {
            "label": "Search documents",
            "placeholder": "Search titles and text",
            "clear": "Stop searching",
            "results": "Search results",
            "empty": "Type to search the names and text of the listed documents.",
            "none": "No matching documents.",
            "title_query": "GUIDE",
            "title_expected": "Guide",
            "body_query": "publish",
            "body_expect": "Publishing guide",
            "truncated": "The AI index lists more than",
            "failed": "documents could not be loaded",
            "bytes_truncated": "Reading stopped at the",
        },
        "theme": {
            "label": "Theme",
            "options": (("auto", "Auto"), ("light", "Light"), ("dark", "Dark")),
            "copy": "Copy",
            "copied": "Copied",
            "manual": "Select the code manually",
        },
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
        items: [...nav.querySelectorAll("details a")].map(a => ({
          text: a.textContent.trim(),
          href: absolute(a.getAttribute("href")),
          current: a.getAttribute("aria-current")
        }))
      };
    })(),
    search: (() => {
      const nav = byId("documents");
      const root = nav ? nav.querySelector("search") : null;
      if (!root) return null;
      const input = root.querySelector("input");
      const label = root.querySelector("label");
      const clear = root.querySelector("button");
      const status = root.querySelector("p");
      const list = root.querySelector("ul");
      return {
        state: root.getAttribute("data-state"),
        failed: Number(root.getAttribute("data-failed") || "0"),
        truncated: root.getAttribute("data-truncated"),
        ariaLabel: root.getAttribute("aria-label"),
        label: label ? label.textContent.trim() : null,
        labelFor: label ? label.getAttribute("for") : null,
        placeholder: input ? input.getAttribute("placeholder") : null,
        type: input ? input.getAttribute("type") : null,
        ariaControls: input ? input.getAttribute("aria-controls") : null,
        describedBy: input ? input.getAttribute("aria-describedby") : null,
        clear: clear ? clear.textContent.trim() : null,
        statusRole: status ? status.getAttribute("role") : null,
        statusLive: status ? status.getAttribute("aria-live") : null,
        statusText: status ? status.textContent.trim() : null,
        listLabel: list ? list.getAttribute("aria-label") : null,
        listHidden: list ? list.hidden : null,
        results: list ? [...list.querySelectorAll("li")].map((item) => {
          const link = item.querySelector("a");
          const snippet = item.querySelector("p");
          return {
            title: link ? link.textContent : null,
            href: link ? link.getAttribute("href") : null,
            resolved: link ? absolute(link.getAttribute("href")) : null,
            current: link ? link.getAttribute("aria-current") : null,
            snippet: snippet ? snippet.textContent : null
          };
        }) : []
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
        items: [...nav.querySelectorAll("details a")].map(a => ({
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

# Phase 5B: the theme select and the per-block copy button. The clipboard is
# stubbed from the first script of every document, so no check reaches the real
# clipboard and each click can be compared with the code text exactly.
CLIPBOARD_STUB = r"""
(() => {
  window.__copies = [];
  window.__copyMode = "resolve";
  window.__clipboardUnavailable = false;
  const write = (text) => {
    window.__copies.push(String(text));
    if (window.__copyMode === "reject") {
      return Promise.reject(new Error("clipboard rejected"));
    }
    if (window.__copyMode === "throw") throw new Error("clipboard threw");
    return Promise.resolve();
  };
  const clipboard = () => window.__clipboardUnavailable ? undefined :
    {writeText: write};
  // A stub that cannot be installed must be visible to the checks, so they
  // stop instead of falling through to the real clipboard.
  window.__clipboardStub = false;
  try {
    Object.defineProperty(Navigator.prototype, "clipboard", {
      configurable: true,
      get: clipboard
    });
    window.__clipboardStub = true;
  } catch (error) {
    try {
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        get: clipboard
      });
      window.__clipboardStub = true;
    } catch (error2) {
      window.__clipboardStub = false;
    }
  }
})()
"""

# Temporary Storage.prototype overrides for the unavailable-storage case. The
# document restores the originals itself before the next reload removes the
# whole override by id.
STORAGE_BROKEN = r"""
(() => {
  const proto = Storage.prototype;
  const original = {
    getItem: proto.getItem,
    setItem: proto.setItem,
    removeItem: proto.removeItem
  };
  window.__restoreStorage = () => {
    proto.getItem = original.getItem;
    proto.setItem = original.setItem;
    proto.removeItem = original.removeItem;
  };
  const deny = () => { throw new DOMException("denied", "SecurityError"); };
  proto.getItem = deny;
  proto.setItem = deny;
  proto.removeItem = deny;
})()
"""

THEME_STATE = r"""
(() => {
  const root = document.documentElement;
  const select = document.getElementById("theme");
  const bar = document.querySelector(".bar");
  const value = (el, prop) => el ? getComputedStyle(el).getPropertyValue(prop) : null;
  const paint = (el) => el ? [value(el, "color"), value(el, "background-color")] : null;
  const label = (() => {
    if (!select) return null;
    const explicit = select.getAttribute("aria-label");
    if (explicit) return explicit.trim().replace(/[：:]\s*$/, "");
    const ids = select.getAttribute("aria-labelledby");
    if (ids) {
      return ids.split(/\s+/).map((id) => {
        const node = document.getElementById(id);
        return node ? node.textContent : "";
      }).join(" ").replace(/[：:]\s*$/, "").trim();
    }
    if (select.labels && select.labels.length) {
      return select.labels[0].textContent.replace(/[：:]\s*$/, "").trim();
    }
    return null;
  })();
  const parse = (text) => {
    const match = text && text.match(/rgba?\(([^)]+)\)/);
    if (!match) return null;
    const parts = match[1].split(",").map(Number);
    return {r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1};
  };
  const luminance = (color) => {
    const channel = (input) => {
      const channelValue = input / 255;
      return channelValue <= 0.03928 ? channelValue / 12.92 :
        Math.pow((channelValue + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * channel(color.r) + 0.7152 * channel(color.g) +
      0.0722 * channel(color.b);
  };
  const backdrop = (el) => {
    for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
      const color = parse(getComputedStyle(node).backgroundColor);
      if (color && color.a >= 0.99) return color;
    }
    return {r: 255, g: 255, b: 255, a: 1};
  };
  const ratio = (el) => {
    if (!el) return null;
    const ink = parse(getComputedStyle(el).color);
    if (!ink) return null;
    const back = backdrop(el);
    const high = Math.max(luminance(ink), luminance(back)) + 0.05;
    const low = Math.min(luminance(ink), luminance(back)) + 0.05;
    return Math.round((high / low) * 100) / 100;
  };
  // A blocked origin answers `length`, `key()` and `getItem()` with a
  // SecurityError, so the probe must swallow it: the theme check needs to see
  // the fallback, not a crashed evaluation. `denied` tells that check the
  // denial really happened instead of the stub silently failing.
  const storage = (() => {
    const reading = {denied: false, keys: [], stored: null};
    try {
      for (let index = 0; index < localStorage.length; index += 1) {
        reading.keys.push(localStorage.key(index));
      }
      reading.stored = localStorage.getItem("ai1stmd.theme");
    } catch (error) {
      reading.denied = true;
    }
    return reading;
  })();
  return {
    ready: root.dataset.viewer || "",
    inBar: !!(bar && select && bar.contains(select)),
    value: select ? select.value : null,
    dataTheme: root.getAttribute("data-theme"),
    label: label,
    disabled: select ? select.disabled : null,
    options: select ? [...select.options].map((option) => ({
      value: option.value,
      text: option.textContent.trim()
    })) : [],
    colors: {
      body: paint(document.body),
      bar: paint(bar),
      sheet: paint(document.querySelector(".sheet")),
      pressed: paint(document.querySelector('#rendered[aria-pressed="true"]')),
      copy: paint(document.querySelector("#document button.copy-code")),
      theme: paint(select)
    },
    contrast: {
      article: ratio(document.querySelector("#document p")),
      copy: ratio(document.querySelector("#document button.copy-code")),
      pressed: ratio(document.querySelector('#rendered[aria-pressed="true"]')),
      status: ratio(document.querySelector("#document .copy-status")),
      theme: ratio(select)
    },
    keys: storage.keys,
    stored: storage.stored,
    storageDenied: storage.denied
  };
})()
"""

FOCUS_STATE = r"""
(() => {
  const el = document.activeElement;
  if (!el) return {id: "", cls: "", visible: false, ring: false};
  const style = getComputedStyle(el);
  return {
    id: el.id || "",
    cls: typeof el.className === "string" ? el.className : "",
    visible: el.matches(":focus-visible"),
    ring: (style.outlineStyle !== "none" && parseFloat(style.outlineWidth) > 0) ||
      style.boxShadow !== "none"
  };
})()
"""

HEADING_ANCHORS = r"""
(() => ({
  ids: [...document.querySelectorAll(
    "#document h1[id], #document h2[id], #document h3[id]")].map((heading) => heading.id),
  links: [...document.querySelectorAll("#document a.heading-anchor")]
    .map((link) => link.getAttribute("href"))
}))()
"""

NARROW_LAYOUT = r"""
(() => {
  const rect = (el) => {
    if (!el) return null;
    const box = el.getBoundingClientRect();
    return {left: box.left, right: box.right, width: box.width};
  };
  const pre = document.querySelector("#document pre");
  const style = pre ? getComputedStyle(pre) : null;
  return {
    width: innerWidth,
    scrollWidth: document.documentElement.scrollWidth,
    theme: rect(document.getElementById("theme")),
    copy: rect(document.querySelector("#document button.copy-code")),
    pre: pre ? {
      overflowX: style.overflowX,
      scrollWidth: pre.scrollWidth,
      clientWidth: pre.clientWidth
    } : null
  };
})()
"""

COPY_STATE = r"""
(() => {
  const blocks = [...document.querySelectorAll("#document pre")].map((pre) => {
    const holder = pre.parentElement || pre;
    const button = holder.querySelector("button.copy-code");
    const status = holder.querySelector(".copy-status");
    return {
      text: (pre.querySelector("code") || pre).textContent,
      button: !!button,
      name: button ? (button.getAttribute("aria-label") || button.textContent).trim() : null,
      inPre: button ? pre.contains(button) : null,
      status: !!status,
      role: status ? status.getAttribute("role") : null,
      statusText: status ? status.textContent.trim() : null,
      statusInPre: status ? pre.contains(status) : null
    };
  });
  const selection = getSelection();
  const code = document.querySelector("#document pre code") ||
    document.querySelector("#document pre");
  const range = selection.rangeCount ? selection.getRangeAt(0) : null;
  // Guarded like THEME_STATE: the copy checks run beside a theme select that
  // may be reading a blocked store, and a throwing probe would hide the UI
  // state the click assertions look at.
  const stored = (() => {
    try {
      return {denied: false, value: localStorage.getItem("ai1stmd.theme")};
    } catch (error) {
      return {denied: true, value: null};
    }
  })();
  return {
    ready: document.documentElement.dataset.viewer || "",
    stub: window.__clipboardStub === true,
    blocks: blocks,
    copies: (window.__copies || []).slice(),
    selection: {
      // range.toString() keeps the trailing LF that Selection.toString() drops.
      text: range ? range.toString() : "",
      ranges: selection.rangeCount,
      inside: !!(range && code && code.contains(range.startContainer) &&
        code.contains(range.endContainer))
    },
    stored: stored.value,
    storageDenied: stored.denied
  };
})()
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


def add_code_document(root):
    """Add one multi-line code block used by the copy checks."""
    for prefix in (root, root / "project"):
        (prefix / CODE_DOC).write_text(CODE_BODY, encoding="utf-8")


def install_manual_fixtures(root, lang):
    """Write the Phase 5C manual into both prepared deployments.

    This runs after the earlier phases, because the manual replaces the repo's
    own `index.md` and `llms.txt`; those checks pin the original four entries.
    """
    spec = MANUAL[lang]
    for prefix in (root, root / "project"):
        (prefix / "docs").mkdir(exist_ok=True)
        (prefix / MANUAL_INDEX).write_text(spec["index"], encoding="utf-8")
        (prefix / MANUAL_LLMS).write_text(spec["llms"], encoding="utf-8")
        (prefix / SETUP_DOC).write_text(spec["setup"], encoding="utf-8")
        (prefix / CARE_DOC).write_text(spec["care"], encoding="utf-8")
        (prefix / EXTRA_DOC).write_text(spec["extra"], encoding="utf-8")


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


def direct_bytes(url, timeout=10.0):
    """The status and body of a plain HTTP GET, bypassing every proxy.

    The browser has its own cache; this reads the deployment the same way an
    AI or a downloader would, so the check can compare the served bytes with
    the file the editor just changed.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as response:
        return response.status, response.read()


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


def wait_reached(browser, session, anchor, timeout=5.0):
    """Wait for the page's own fragment jump to `anchor`, then report it.

    `visit` stops at the drawn article, which can be before the browser has
    scrolled to the fragment, so one snapshot may still show the heading below
    the fold. The position is re-read until `reached` accepts it; the last
    snapshot is returned even when it never does, so the caller records the
    failure instead of raising.
    """
    deadline = time.time() + timeout
    while True:
        value = snap(browser, session)
        if reached(value, anchor) or time.time() >= deadline:
            return value
        time.sleep(0.05)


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


def search_state(browser, session):
    """The search region as the reader sees it, or None without an index."""
    return snap(browser, session)["search"]


def type_search(browser, session, value):
    """Type into the search box the way a reader does."""
    return browser.evaluate(
        session,
        "(() => { const input = document.querySelector('#documents search input');"
        " if (!input) return false; input.focus(); input.value = %s;"
        " input.dispatchEvent(new Event('input', {bubbles: true})); return true; })()"
        % json.dumps(value),
    )


def click_search_button(browser, session):
    return browser.evaluate(
        session,
        "(() => { const button = document.querySelector('#documents search button');"
        " if (!button) return false; button.click(); return true; })()",
    )


def click_document_item(browser, session, href):
    """Click the document list entry whose absolute link is exactly `href`."""
    expression = """(() => {
      const link = [...document.querySelectorAll("#documents details a")]
        .find(a => a.href === %s);
      if (!link) return false;
      link.click();
      return true;
    })()""" % json.dumps(href)
    return browser.evaluate(session, expression)


def click_search_result(browser, session, resolved):
    """Click the result whose absolute link is exactly `resolved`."""
    expression = """(() => {
      const wanted = %s;
      const link = [...document.querySelectorAll("#search-results a")]
        .find(a => a.href === wanted);
      if (!link) return false;
      link.click();
      return true;
    })()""" % json.dumps(resolved)
    return browser.evaluate(session, expression)


def wait_search(browser, session, timeout=25.0):
    """Wait until the search is not loading any more."""
    deadline = time.time() + timeout
    value = None
    while time.time() < deadline:
        try:
            value = search_state(browser, session)
        except CDPError:
            value = None
        if value and value["state"] != "running":
            return value
        time.sleep(0.05)
    return value


def search_requests(requests):
    """Document reads that only the search could have asked for."""
    return document_requests(requests)


def wait_ready_at(browser, session, url, timeout=30.0):
    """Wait for a click-driven navigation to reach `url` and settle."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            actual = current_url(browser, session)
            state = browser.evaluate(session, WAIT_SETTLED)
        except CDPError:
            actual, state = None, ""
        if same_url(url, actual) and state == "ready":
            return True
        time.sleep(0.05)
    return False


def check_search(browser, session, expected, lang, base, requests):
    """Phase 5A: a localized search over the very list the page shows.

    The search is a filter, not a crawl: it reads nothing for a blank input and
    only the documents `llms.txt` names once the reader types. Labels, the
    empty hint and the no-match message must be in the archive's language, a
    result must be a validated `?page=` link, and the excerpt must be the
    document's own text with the match inside it.
    """
    label = "検索" + base
    spec = expected["search"]
    visit(browser, session, page_url(base, "docs/guide.md"))
    shown, value = wait_documents(browser, session)
    search = value["search"]
    record(label + ": 検索欄を表示", shown and search is not None, search)
    if not search:
        return

    record(label + ": 言語別の表示名",
           (search["label"], search["placeholder"], search["clear"],
            search["listLabel"]) ==
           (spec["label"], spec["placeholder"], spec["clear"], spec["results"]),
           search)
    record(label + ": 入力に表示名を関連付け",
           search["labelFor"] == "search-input" and search["type"] == "search" and
           search["ariaControls"] == "search-results" and
           search["describedBy"] == "search-status",
           search)
    record(label + ": 状態は読み上げ領域",
           search["statusRole"] == "status" and search["statusLive"] == "polite",
           search)
    record(label + ": 結果一覧の表示名", search["listLabel"] == spec["results"], search)
    record(label + ": 未入力の案内",
           search["state"] == "idle" and search["statusText"] == spec["empty"] and
           search["results"] == [], search)

    # --- nothing is fetched for a blank input --------------------------
    requests.write_bytes(b"")
    type_search(browser, session, "   ")
    time.sleep(0.3)
    record(label + ": 空白の入力では取得しない", search_requests(requests) == [],
           search_requests(requests))

    # --- the label matches, ASCII case-insensitively -------------------
    requests.write_bytes(b"")
    type_search(browser, session, spec["title_query"])
    search = wait_search(browser, session)
    titles = [row["title"] for row in search["results"]] if search else []
    fetched = search_requests(requests)
    record(label + ": 文書名の大文字小文字を無視",
           search is not None and search["state"] == "results" and
           spec["title_expected"] in titles, (titles, search))
    record(label + ": 入力後に一覧の文書だけを取得",
           fetched and all(path in [base + target for target in DOCUMENTS_TARGETS]
                           for path in fetched) and
           base + "docs/guide.md" not in fetched,
           fetched)
    destinations = {ORIGIN + base + "?page=" + target for target in DOCUMENTS_TARGETS}
    rows = search["results"] if search else []
    record(label + ": 結果は検証済みの ?page= だけ",
           search is not None and
           all((row["href"] or "").startswith("./?page=") and
               row["resolved"] in destinations for row in rows),
           [row["resolved"] for row in rows])

    # --- the body matches as a plain substring -------------------------
    type_search(browser, session, spec["body_query"])
    search = wait_search(browser, session)
    rows = search["results"] if search else []
    hit = [row for row in rows if row["title"] == spec["title_expected"]]
    snippet = hit[0]["snippet"] if hit else None
    record(label + ": 本文の部分一致",
           search is not None and search["state"] == "results" and hit, rows)
    record(label + ": 一致箇所の抜粋", snippet is not None and
           spec["body_expect"] in snippet, snippet)
    record(label + ": 抜粋は上限内",
           all(row["snippet"] is None or len(row["snippet"]) <= 162 for row in rows),
           [len(row["snippet"]) for row in rows if row["snippet"]])

    # --- another query reuses the in-memory copies ---------------------
    requests.write_bytes(b"")
    type_search(browser, session, spec["body_query"].upper()
                if spec["body_query"].isascii() else spec["body_query"])
    search = wait_search(browser, session)
    record(label + ": 同じ文書を再取得しない", search_requests(requests) == [],
           search_requests(requests))

    # --- no match is its own state -------------------------------------
    type_search(browser, session, "zzz-no-such-document-zzz")
    search = wait_search(browser, session)
    record(label + ": 一致なしの案内",
           search is not None and search["state"] == "none" and
           search["statusText"] == spec["none"] and search["listHidden"] is True,
           search)

    # --- a result opens a document other than the open one -------------
    # The title query names the other entries too: following one of those must
    # load that file, not point back at the guide already being read.
    type_search(browser, session, spec["title_query"])
    search = wait_search(browser, session)
    here = page_url(base, "docs/guide.md")
    rows = search["results"] if search else []
    picked = next((row for row in rows if row["resolved"] and
                   row["resolved"] != here), None)
    record(label + ": 開いている文書とは別の結果", picked is not None, rows)
    if picked is None:
        record(label + ": 結果から移動", False, "no result outside the open document")
    else:
        try:
            clicked = click_search_result(browser, session, picked["resolved"])
        except CDPError:
            # The click starts a navigation, which may end the JS context the
            # reply needed. The URL and the finished page are what matter.
            clicked = True
        record(label + ": 検索結果のリンクを押せる", clicked is not False, clicked)
        record(label + ": 検索結果から移動",
               clicked is not False and
               wait_ready_at(browser, session, picked["resolved"]),
               picked["resolved"])
        after = snap(browser, session)
        link = picked["href"] or ""
        target = unquote(link[len("./?page="):]) if link.startswith("./?page=") else ""
        record(label + ": 移動先は結果の文書",
               bool(target) and after["sourceHref"] == ORIGIN + base + target,
               after["sourceHref"])
        record(label + ": 開いていた文書とは別へ移動",
               after["href"] != here, after["href"])

    # --- the button stops the search and empties the box ---------------
    visit(browser, session, page_url(base, "docs/guide.md"))
    wait_documents(browser, session)
    type_search(browser, session, spec["body_query"])
    wait_search(browser, session)
    click_search_button(browser, session)
    cleared = search_state(browser, session)
    record(label + ": 中止で入力を空にする",
           cleared is not None and cleared["state"] == "idle" and
           cleared["statusText"] == spec["empty"] and cleared["results"] == [],
           cleared)

    if lang == "en":
        shown_text = " ".join([spec["empty"], spec["none"],
                               (search or {}).get("statusText") or ""])
        record(label + ": 英語表示に日本語なし", not has_cjk(shown_text), shown_text)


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


def theme_state(browser, session):
    return browser.evaluate(session, THEME_STATE)


def wait_theme(browser, session, condition, timeout=8.0):
    """Poll the theme select until `condition` holds; return the last reading.

    A colour transition can answer between two frames, so the caller compares
    computed colours and this helper simply keeps asking instead of sleeping a
    fixed time.
    """
    deadline = time.time() + timeout
    value = theme_state(browser, session)
    while not condition(value):
        if time.time() >= deadline:
            return value
        time.sleep(0.05)
        value = theme_state(browser, session)
    return value


def set_theme(browser, session, value):
    """Choose an option the way a reader's own change event reports it."""
    return browser.evaluate(
        session,
        "(() => { const select = document.getElementById('theme');"
        " if (!select) return false; select.value = %s;"
        " select.dispatchEvent(new Event('input', {bubbles: true}));"
        " select.dispatchEvent(new Event('change', {bubbles: true}));"
        " return select.value; })()" % json.dumps(value),
    )


def emulated_scheme(browser, session, scheme):
    """Report the OS colour scheme through CDP, not through the page."""
    features = [] if scheme is None else [
        {"name": "prefers-color-scheme", "value": scheme}]
    browser.call("Emulation.setEmulatedMedia", {"features": features}, session)


def press_tab(browser, session):
    for kind in ("keyDown", "keyUp"):
        browser.call(
            "Input.dispatchKeyEvent",
            {"type": kind, "key": "Tab", "code": "Tab",
             "windowsVirtualKeyCode": 9, "nativeVirtualKeyCode": 9},
            session,
        )


def read_focus(browser, session):
    return browser.evaluate(session, FOCUS_STATE)


def tab_to(browser, session, predicate, limit=60):
    """Tab from the current place until the focus satisfies `predicate`."""
    focused = read_focus(browser, session)
    for _ in range(limit):
        press_tab(browser, session)
        focused = read_focus(browser, session)
        if predicate(focused):
            break
    return focused


def wait_source(browser, session, shown, timeout=8.0):
    """Wait until the raw pane is shown (or hidden) and the article matches."""
    deadline = time.time() + timeout
    state = {}
    while time.time() < deadline:
        try:
            state = browser.evaluate(
                session,
                "({source: !document.getElementById('source').hidden,"
                " article: !document.getElementById('document').hidden})",
            )
        except CDPError:
            state = {}
        if state.get("source") is shown and state.get("article") is not shown:
            return True, state
        time.sleep(0.05)
    return False, state


def wait_layout(browser, session, width, timeout=8.0):
    """Poll the narrow layout until the viewport really has `width`."""
    deadline = time.time() + timeout
    layout = browser.evaluate(session, NARROW_LAYOUT)
    while layout["width"] != width and time.time() < deadline:
        time.sleep(0.05)
        layout = browser.evaluate(session, NARROW_LAYOUT)
    return layout


def check_theme(browser, session, expected, base):
    """Phase 5B: one themed select in the bar follows or overrides the OS.

    `auto` must track a changed OS colour scheme, `light` and `dark` must win
    over it (pressed colours included), the choice must survive a reload under
    the one stored key, and missing or broken storage must fall back to
    `auto`. Focus and contrast are checked in both themes, and the narrow
    layout must keep the select and the copy button on screen without
    widening the document.
    """
    label = "テーマ" + base
    spec = expected["theme"]
    try:
        emulated_scheme(browser, session, "light")
        visit(browser, session, page_url(base, "docs/guide.md"))
        browser.evaluate(session, "localStorage.removeItem('ai1stmd.theme')")
        reload_page(browser, session)
        browser.evaluate(session, WAIT_SETTLED)
        value = wait_theme(browser, session,
                           lambda state: state["value"] == "auto" and
                           state["dataTheme"] == "auto")
        record(label + ": .bar に select#theme", value["inBar"], value["inBar"])
        record(label + ": 言語別のラベル", value["label"] == spec["label"], value["label"])
        options = [(option["value"], option["text"]) for option in value["options"]]
        record(label + ": 選択肢", options == list(spec["options"]), options)
        record(label + ": 既定はauto",
               value["value"] == "auto" and value["dataTheme"] == "auto" and
               value["disabled"] is False,
               (value["value"], value["dataTheme"], value["disabled"]))
        light = value["colors"]
        record(label + ": 明色のコントラスト",
               all(level is not None and level >= 4.5
                   for level in value["contrast"].values()), value["contrast"])

        focused = tab_to(browser, session, lambda state: state["id"] == "theme")
        record(label + ": キーボードで到達", focused["id"] == "theme", focused)
        record(label + ": focus-visible", focused["visible"] and focused["ring"], focused)

        emulated_scheme(browser, session, "dark")
        value = wait_theme(browser, session,
                           lambda state: state["colors"] != light and
                           state["dataTheme"] == "auto")
        dark = value["colors"]
        record(label + ": autoはOSの暗色に追従",
               value["value"] == "auto" and value["dataTheme"] == "auto" and
               dark != light, (value["value"], value["dataTheme"]))

        emulated_scheme(browser, session, "light")
        value = wait_theme(browser, session,
                           lambda state: state["colors"] == light and
                           state["dataTheme"] == "auto")
        record(label + ": autoはOSの明色に戻る", value["colors"] == light, value["colors"])

        set_theme(browser, session, "dark")
        value = wait_theme(browser, session,
                           lambda state: state["value"] == "dark" and
                           state["dataTheme"] == "dark" and state["colors"] == dark)
        record(label + ": OS明色でも手動の暗色",
               value["value"] == "dark" and value["dataTheme"] == "dark" and
               value["colors"] == dark, (value["value"], value["dataTheme"]))
        record(label + ": 押下色もテーマに追従",
               dark["pressed"] != light["pressed"] and
               value["colors"]["pressed"] == dark["pressed"],
               (dark["pressed"], value["colors"]["pressed"]))
        record(label + ": 暗色のコントラスト",
               all(level is not None and level >= 4.5
                   for level in value["contrast"].values()), value["contrast"])
        focused = read_focus(browser, session)
        record(label + ": 暗色でもfocus-visible",
               focused["id"] == "theme" and focused["visible"] and
               focused["ring"], focused)

        anchors = browser.evaluate(session, HEADING_ANCHORS)
        record(label + ": 見出しアンカーを保持",
               bool(anchors["ids"]) and
               anchors["links"] == ["#" + heading for heading in anchors["ids"]],
               anchors)
        browser.evaluate(session, "document.getElementById('raw').click()")
        ok, state = wait_source(browser, session, True)
        record(label + ": 原文表示を保持", ok, state)
        browser.evaluate(session, "document.getElementById('rendered').click()")
        ok, state = wait_source(browser, session, False)
        record(label + ": 整形表示に戻る", ok, state)

        emulated_scheme(browser, session, "dark")
        set_theme(browser, session, "light")
        value = wait_theme(browser, session,
                           lambda state: state["value"] == "light" and
                           state["dataTheme"] == "light" and state["colors"] == light)
        record(label + ": OS暗色でも手動の明色",
               value["dataTheme"] == "light" and value["colors"] == light,
               (value["value"], value["dataTheme"]))

        keys = [key for key in value["keys"] if key.startswith("ai1stmd.")]
        record(label + ": 保存キーは ai1stmd.theme のみ",
               keys == ["ai1stmd.theme"] and value["stored"] == "light",
               (keys, value["stored"]))

        reload_page(browser, session)
        browser.evaluate(session, WAIT_SETTLED)
        value = wait_theme(browser, session,
                           lambda state: state["value"] == "light" and
                           state["dataTheme"] == "light" and state["colors"] == light)
        record(label + ": 再読込で保持",
               value["value"] == "light" and value["dataTheme"] == "light" and
               value["colors"] == light, (value["value"], value["dataTheme"]))

        browser.evaluate(session, "localStorage.setItem('ai1stmd.theme', 'sepia')")
        reload_page(browser, session)
        browser.evaluate(session, WAIT_SETTLED)
        value = wait_theme(browser, session,
                           lambda state: state["value"] == "auto" and
                           state["dataTheme"] == "auto")
        record(label + ": 不正値はauto",
               value["value"] == "auto" and value["dataTheme"] == "auto",
               (value["value"], value["dataTheme"]))

        identifier = browser.call(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": STORAGE_BROKEN}, session).get("identifier")
        try:
            reload_page(browser, session)
            browser.evaluate(session, WAIT_SETTLED)
            value = wait_theme(browser, session,
                               lambda state: state["ready"] == "ready" and
                               state["value"] == "auto" and
                               state["dataTheme"] == "auto")
            record(label + ": 保存領域が使えなくてもauto",
                   value["ready"] == "ready" and value["value"] == "auto" and
                   value["dataTheme"] == "auto",
                   (value["ready"], value["value"], value["dataTheme"]))
            # Without this the fallback above could pass on storage that never
            # denied anything, so the denial itself is asserted.
            record(label + ": 保存領域の拒否を確認",
                   value["storageDenied"] is True and value["stored"] is None,
                   (value["storageDenied"], value["stored"]))
            denied = copy_state(browser, session)
            record(label + ": 拒否中もコピー状態を読める",
                   denied["storageDenied"] is True and denied["stored"] is None,
                   (denied["storageDenied"], denied["stored"]))
            set_theme(browser, session, "dark")
            value = wait_theme(browser, session,
                               lambda state: state["dataTheme"] == "dark")
            record(label + ": 保存できなくても切替できる",
                   value["value"] == "dark" and value["dataTheme"] == "dark",
                   (value["value"], value["dataTheme"]))
        finally:
            browser.call("Page.removeScriptToEvaluateOnNewDocument",
                         {"identifier": identifier}, session)
            browser.evaluate(
                session, "window.__restoreStorage && window.__restoreStorage()")
            reload_page(browser, session)
            browser.evaluate(session, WAIT_SETTLED)

        set_theme(browser, session, "dark")
        wait_theme(browser, session, lambda state: state["dataTheme"] == "dark")
        browser.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 375, "height": 667, "deviceScaleFactor": 3, "mobile": True},
            session)
        layout = wait_layout(browser, session, 375)
        record(label + ": 狭い画面でテーマ選択が見える",
               layout["theme"] is not None and
               layout["theme"]["width"] > 0 and 0 <= layout["theme"]["left"] and
               layout["theme"]["right"] <= layout["width"], layout["theme"])
        record(label + ": 狭い画面でコピーが見える",
               layout["copy"] is not None and layout["copy"]["width"] > 0 and
               0 <= layout["copy"]["left"] and
               layout["copy"]["right"] <= layout["width"], layout["copy"])
        record(label + ": 狭い画面で本文がはみ出さない",
               layout["scrollWidth"] <= layout["width"] + 1 and
               layout["pre"] is not None and
               layout["pre"]["overflowX"] in ("auto", "scroll"),
               (layout["scrollWidth"], layout["width"], layout["pre"]))
        narrow = theme_state(browser, session)
        record(label + ": 狭い画面のコントラスト",
               all(level is not None and level >= 4.5
                   for level in narrow["contrast"].values()),
               narrow["contrast"])
    finally:
        browser.call("Emulation.clearDeviceMetricsOverride", {}, session)
        emulated_scheme(browser, session, None)
        try:
            browser.evaluate(session, "localStorage.removeItem('ai1stmd.theme')")
        except CDPError:
            pass


def copy_state(browser, session):
    return browser.evaluate(session, COPY_STATE)


def wait_copy(browser, session, condition, timeout=10.0):
    """Poll the copy UI until `condition` holds; return the last reading."""
    deadline = time.time() + timeout
    value = copy_state(browser, session)
    while not condition(value):
        if time.time() >= deadline:
            return value
        time.sleep(0.05)
        value = copy_state(browser, session)
    return value


def first_block(value):
    """The first block's reading, or an empty one when none rendered."""
    return value["blocks"][0] if value["blocks"] else {}


def click_copy(browser, session):
    """Click the first code block's own button, exactly like a reader."""
    return browser.evaluate(
        session,
        "(() => { const button = document.querySelector('#document button.copy-code');"
        " if (!button) return false; button.click(); return true; })()",
    )


def check_copy(browser, session, expected, base):
    """Phase 5B: every code block copies itself only when clicked.

    The stub installed for the whole run records each `writeText` argument, so
    a click can be compared with the block's own text including spaces and
    newlines. A rejected promise, a throw and an unavailable clipboard must
    select the text instead, and neither mount nor other interaction may reach
    the clipboard at all.
    """
    label = "コピー" + base
    spec = expected["theme"]
    state = visit(browser, session, page_url(base, CODE_DOC))
    value = wait_copy(browser, session,
                      lambda reading: reading["ready"] == "ready" and
                      bool(reading["blocks"]))
    blocks = value["blocks"]
    record(label + ": コードごとにボタン",
           state == "ready" and bool(blocks) and
           all(block["button"] and not block["inPre"] for block in blocks), blocks)
    record(label + ": コードごとに状態表示",
           bool(blocks) and all(block["status"] and block["role"] == "status" and
                                not block["statusInPre"] for block in blocks), blocks)
    record(label + ": 言語別のボタン名",
           bool(blocks) and all(block["name"] == spec["copy"] for block in blocks),
           [block["name"] for block in blocks])
    record(label + ": 表示時に書き込まない", value["copies"] == [], value["copies"])
    if not value["stub"]:
        record(label + ": クリップボードを差し替え", False, value["stub"])
        return
    text = blocks[0]["text"] if blocks else ""
    record(label + ": 空白と改行を保持",
           "\n\tlet value = 1;" in text and "\n\n    println!" in text, text)

    set_theme(browser, session, "dark")
    wait_theme(browser, session, lambda reading: reading["dataTheme"] == "dark")
    focused = tab_to(browser, session,
                     lambda state: "copy-code" in state["cls"].split())
    record(label + ": キーボードで到達",
           "copy-code" in focused["cls"].split(), focused)
    record(label + ": focus-visible", focused["visible"] and focused["ring"], focused)
    value = copy_state(browser, session)
    record(label + ": 他の操作では書き込まない", value["copies"] == [], value["copies"])

    record(label + ": 明示クリック", click_copy(browser, session), "click")
    value = wait_copy(browser, session,
                      lambda reading: len(reading["copies"]) == 1 and
                      first_block(reading).get("statusText") == spec["copied"])
    record(label + ": 完了の案内",
           first_block(value).get("statusText") == spec["copied"],
           first_block(value).get("statusText"))
    record(label + ": コード本文だけを書き込む", value["copies"] == [text],
           value["copies"])

    browser.evaluate(
        session, "getSelection().removeAllRanges(); window.__copyMode = 'reject'")
    click_copy(browser, session)
    value = wait_copy(browser, session,
                      lambda reading: len(reading["copies"]) == 2 and
                      first_block(reading).get("statusText") == spec["manual"])
    record(label + ": 拒否でも同じ文字列", value["copies"] == [text, text],
           value["copies"])
    record(label + ": 拒否時は選択に切り替える",
           value["selection"]["inside"] and value["selection"]["text"] == text,
           value["selection"])
    record(label + ": 拒否時の案内",
           first_block(value).get("statusText") == spec["manual"],
           first_block(value).get("statusText"))

    browser.evaluate(
        session, "getSelection().removeAllRanges(); window.__copyMode = 'throw'")
    click_copy(browser, session)
    value = wait_copy(browser, session,
                      lambda reading: len(reading["copies"]) == 3 and
                      first_block(reading).get("statusText") == spec["manual"])
    record(label + ": 例外でも選択に切り替える",
           value["copies"][2:] == [text] and value["selection"]["inside"] and
           value["selection"]["text"] == text and
           first_block(value).get("statusText") == spec["manual"],
           (value["selection"], first_block(value).get("statusText")))

    browser.evaluate(
        session,
        "getSelection().removeAllRanges(); window.__clipboardUnavailable = true")
    click_copy(browser, session)
    value = wait_copy(browser, session,
                      lambda reading: first_block(reading).get("statusText") ==
                      spec["manual"] and reading["selection"]["text"] == text)
    record(label + ": 無効時は書き込まず選択",
           len(value["copies"]) == 3 and value["selection"]["inside"] and
           first_block(value).get("statusText") == spec["manual"],
           (value["copies"], value["selection"]))
    browser.evaluate(
        session,
        "window.__copyMode = 'resolve'; window.__clipboardUnavailable = false;"
        " getSelection().removeAllRanges()")


def check_manual(browser, session, lang, base, requests, root):
    """Phase 5C: one manual, both bases, and only the listed files are read.

    The list is clicked instead of navigated to, the search must stay inside
    the three entries of the manual's own llms.txt, and a changed care page
    must be visible in the rendered article, the source pane and a plain HTTP
    GET after reloading the URL shared from a real heading link.
    """
    spec = MANUAL[lang]
    label = "架空マニュアル" + base
    setup_url = page_url(base, SETUP_DOC)
    care_url = page_url(base, CARE_DOC)
    care_path = base + CARE_DOC
    prefix = root if base == "/" else root / base.strip("/")
    care_file = prefix / CARE_DOC
    care_new = spec["care"].replace(spec["old_line"], spec["new_line"])

    # --- the manual's list is drawn from its llms.txt ------------------
    requests.write_bytes(b"")
    state = visit(browser, session, ORIGIN + base)
    shown, value = wait_documents(browser, session)
    documents = value["documents"]
    items = documents["items"] if documents else []
    record(label + ": 一覧を表示",
           state == "ready" and shown and documents is not None, documents)
    record(label + ": 言語別の一覧項目",
           [item["text"] for item in items] == list(spec["labels"]),
           [item["text"] for item in items])
    destinations = [ORIGIN + base + "?page=" + target
                    for target in (MANUAL_INDEX, SETUP_DOC, CARE_DOC)]
    record(label + ": 一覧のリンク先",
           [unquote(item["href"] or "") for item in items] ==
           [unquote(target) for target in destinations],
           [item["href"] for item in items])
    record(label + ": 未掲載の文書を一覧に載せない",
           all(EXTRA_DOC not in unquote(item["href"] or "") for item in items), items)
    record(label + ": トップ表示は index.md だけを取得",
           document_requests(requests) == [base + MANUAL_INDEX],
           document_requests(requests))

    # --- a real click on the Japanese file name ------------------------
    setup_item = next((item for item in items
                       if same_url(setup_url, item["href"] or "")), None)
    record(label + ": 日本語ファイル名の項目", setup_item is not None, items)
    requests.write_bytes(b"")
    if setup_item is not None:
        try:
            clicked = click_document_item(browser, session, setup_item["href"])
        except CDPError as error:
            # The click starts the navigation that ends the JS context; every
            # other failure is a real one and must not read as a click.
            if CONTEXT_LOST not in str(error):
                raise
            clicked = True
    else:
        clicked = False
    record(label + ": 一覧の項目を押せる", clicked is not False, clicked)
    record(label + ": 一覧から日本語ファイル名へ移動",
           clicked is not False and wait_ready_at(browser, session, setup_url),
           setup_url)
    # The list is filled after the article and the search below reads it, so
    # the snapshot waits for it instead of racing the setup navigation.
    shown, value = wait_documents(browser, session)
    record(label + ": 移動先の本文",
           spec["setup_marker"] in value["articleText"], value["articleText"][:60])
    record(label + ": 原文リンクは実ファイル",
           value["sourceHref"] == ORIGIN + base + quote(SETUP_DOC),
           value["sourceHref"])
    record(label + ": 現在の一覧項目",
           shown and value["documents"] is not None and
           [item["current"] for item in value["documents"]["items"]] ==
           [None, "page", None],
           value["documents"]["items"] if value["documents"] else None)
    record(label + ": 一覧クリック後は検索まで日本語文書だけを取得",
           document_requests(requests) == [base + SETUP_DOC],
           document_requests(requests))
    if lang == "en":
        record(label + ": 英語表示に日本語なし",
               not has_cjk(value["articleText"]), value["articleText"][:60])

    # --- the search reads only the listed files, once each -------------
    requests.write_bytes(b"")
    type_search(browser, session, spec["old_query"])
    search = wait_search(browser, session)
    rows = search["results"] if search else []
    hit = next((row for row in rows if row["title"] == spec["labels"][2]), None)
    record(label + ": 固有の手順で検索",
           search is not None and search["state"] == "results" and
           len(rows) == 1 and hit is not None, rows)
    record(label + ": 抜粋にその手順",
           hit is not None and spec["old_query"] in (hit["snippet"] or ""),
           hit["snippet"] if hit else None)
    record(label + ": 検索は未取得の一覧文書を順に一度ずつ取得",
           document_requests(requests) == [base + MANUAL_INDEX, care_path],
           document_requests(requests))
    record(label + ": 未掲載の文書を検索で取得しない",
           EXTRA_DOC not in document_requests(requests), document_requests(requests))
    if hit is None:
        return

    # --- the result opens care.md -------------------------------------
    requests.write_bytes(b"")
    try:
        clicked = click_search_result(browser, session, hit["resolved"])
    except CDPError as error:
        if CONTEXT_LOST not in str(error):
            raise
        clicked = True
    record(label + ": 検索結果のリンクを押せる", clicked is not False, clicked)
    record(label + ": 検索結果から care.md へ移動",
           clicked is not False and wait_ready_at(browser, session, care_url),
           care_url)
    value = snap(browser, session)
    record(label + ": care.md の本文",
           spec["care_marker"] in value["articleText"] and
           spec["old_query"] in value["articleText"], value["articleText"][:60])
    record(label + ": 検索結果クリックは care.md だけを取得",
           document_requests(requests) == [care_path], document_requests(requests))

    # --- share a heading by its real href ------------------------------
    # The heading's own marker link appends a "#" to its textContent.
    heading = next((heading for heading in value["headings"]
                    if heading["tag"] == "h2" and
                    heading["text"].rstrip("#").strip() == spec["care_heading"]),
                   None)
    shared = None
    if heading is not None:
        shared = browser.evaluate(
            session,
            "(() => { const heading = document.getElementById(%s);"
            " const link = heading && heading.querySelector('a.heading-anchor');"
            " return link ? link.href : null; })()" % json.dumps(heading["id"]),
        )
    record(label + ": 見出しの共有URLは実際のhref",
           shared is not None and heading is not None and
           unquote(shared) == unquote(care_url + "#" + heading["id"]), shared)
    if shared is not None and heading is not None:
        # The current tab is already on care.md, where this URL would only be
        # a fragment move. A new tab opens the shared link as a real load.
        session = browser.open_page()
        # The care page is short, so a tall window leaves its heading below the
        # fold with nothing to scroll. This tab gets a viewport where the jump
        # can put the heading at the top instead of only at the bottom edge.
        browser.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1024, "height": 400, "deviceScaleFactor": 1, "mobile": False},
            session,
        )
        requests.write_bytes(b"")
        state = visit(browser, session, shared)
        value = wait_reached(browser, session, heading["id"])
        record(label + ": 共有URLは同じ見出しを開く",
               state == "ready" and value["hash"] == "#" + heading["id"] and
               reached(value, heading["id"]),
               (state, value["hash"]))
        record(label + ": 共有URLの本文",
               spec["old_query"] in value["articleText"],
               value["articleText"][:60])
        record(label + ": 共有URLは care.md を一度だけ取得",
               document_requests(requests) == [care_path],
               document_requests(requests))

    # --- change one line, then reload the shared URL -------------------
    old_body = care_file.read_text(encoding="utf-8")
    old_lines = old_body.splitlines()
    new_lines = care_new.splitlines()
    changed = [index for index, (before, after) in enumerate(zip(old_lines, new_lines))
               if before != after]
    record(label + ": care.md の変更は1行だけ",
           old_body == spec["care"] and
           old_body.count(spec["old_line"]) == 1 and
           len(old_lines) == len(new_lines) and len(changed) == 1, changed)
    care_file.write_bytes(care_new.encode("utf-8"))

    requests.write_bytes(b"")
    reload_page(browser, session)
    record(label + ": 再読込で変更後の本文",
           wait_for_document(browser, session, spec["new_query"]),
           spec["new_query"])
    value = snap(browser, session)
    record(label + ": 古い手順は表示されず新しい手順が出る",
           spec["new_query"] in value["articleText"] and
           spec["old_query"] not in value["articleText"],
           value["articleText"][:80])
    if heading is not None:
        record(label + ": 再読込しても共有見出しのURL",
               value["hash"] == "#" + heading["id"], value["hash"])
    record(label + ": 再読込は care.md を一度だけ取得",
           document_requests(requests) == [care_path], document_requests(requests))

    browser.evaluate(session, "document.getElementById('raw').click()")
    ok, state = wait_source(browser, session, True)
    raw = browser.evaluate(session, "document.getElementById('source').textContent")
    record(label + ": 原文表示は変更後の実ファイルと完全一致",
           ok and raw == care_new, (ok, len(raw or ""), len(care_new)))
    browser.evaluate(session, "document.getElementById('rendered').click()")
    wait_source(browser, session, False)

    requests.write_bytes(b"")
    status, body = direct_bytes(ORIGIN + base + CARE_DOC)
    record(label + ": HTTPの本文は変更後の実ファイルと完全一致",
           status == 200 and body == care_new.encode("utf-8") and
           body == care_file.read_bytes(), (status, len(body)))
    record(label + ": 直接取得は care.md を一度だけ",
           document_requests(requests) == [care_path], document_requests(requests))

    # --- the search sees the new bytes, not a stale copy ---------------
    wait_documents(browser, session)
    requests.write_bytes(b"")
    type_search(browser, session, spec["old_query"])
    search = wait_search(browser, session)
    record(label + ": 変更前の検索語は一致なし",
           search is not None and search["state"] == "none" and
           search["results"] == [], search)
    record(label + ": 古い検索語は一覧の未取得分だけを取得",
           document_requests(requests) == [base + MANUAL_INDEX, base + SETUP_DOC],
           document_requests(requests))

    requests.write_bytes(b"")
    type_search(browser, session, spec["new_query"])
    search = wait_search(browser, session)
    rows = search["results"] if search else []
    fresh = next((row for row in rows if same_url(care_url, row["resolved"] or "")),
                 None)
    record(label + ": 変更後の検索語が一致",
           search is not None and search["state"] == "results" and
           fresh is not None and spec["new_query"] in (fresh["snippet"] or ""), rows)
    record(label + ": 同じ表示では再取得しない",
           document_requests(requests) == [], document_requests(requests))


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
        # Install the clipboard stub before any page script runs, so no
        # check can reach the real clipboard or miss a write.
        browser.call(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": CLIPBOARD_STUB}, session)
        for base in BASES:
            check_normal(browser, session, expected, args.lang, base)
            check_missing_document(browser, session, expected, args.lang, base)
            check_rejected_document(browser, session, expected, base)
            check_startup_failure(browser, session, expected, args.lang, base)
            check_japanese_document(browser, session, expected, base)
            check_rejected_japanese(browser, session, expected, base, requests)
            check_contents(browser, session, expected, args.lang, base, requests)
            check_search(browser, session, expected, args.lang, base, requests)
            check_theme(browser, session, expected, base)
            check_copy(browser, session, expected, base)
        # Phase 5C replaces index.md and llms.txt, so it runs only after every
        # earlier phase has finished at both bases.
        root = Path(workspace) / "root"
        install_manual_fixtures(root, args.lang)
        for base in BASES:
            check_manual(browser, session, args.lang, base, requests, root)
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
        add_code_document(root)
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
