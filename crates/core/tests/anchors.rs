//! Phase 4D: heading ids, shared fragments and the in-page contents list.

use ai1stmd_core::{
    anchor_slug, is_anchor_id, page_from_search, parse_document_index, parse_markdown,
    resolve_links, table_of_contents, DocumentPath, Node, ANCHOR_PREFIX, EMPTY_HEADING_ANCHOR,
    MAX_ANCHOR_SLUG_CHARS,
};

/// Plain text of a heading, written independently of the production helper.
fn flat(nodes: &[Node]) -> String {
    let mut out = String::new();
    for node in nodes {
        match node {
            Node::Text(text) | Node::Code(text) => out.push_str(text),
            Node::SoftBreak | Node::HardBreak => out.push(' '),
            Node::Emphasis(children)
            | Node::Strong(children)
            | Node::Strikethrough(children)
            | Node::Link { children, .. } => out.push_str(&flat(children)),
            Node::Image { alt, .. } => out.push_str(alt),
            _ => {}
        }
    }
    out
}

/// Every heading in a parsed document, in document order.
fn headings(nodes: &[Node]) -> Vec<(u8, String, String)> {
    nodes
        .iter()
        .filter_map(|node| match node {
            Node::Heading {
                level,
                id,
                children,
            } => Some((*level, id.clone(), flat(children))),
            _ => None,
        })
        .collect()
}

fn paragraph(nodes: &[Node]) -> &Vec<Node> {
    nodes
        .iter()
        .find_map(|node| match node {
            Node::Paragraph(children) => Some(children),
            _ => None,
        })
        .expect("paragraph")
}

#[test]
fn shipped_documents_get_unique_fragment_safe_ids() {
    let documents = [
        ("index.md", include_str!("../../../site/index.md")),
        ("docs/guide.md", include_str!("../../../site/docs/guide.md")),
        (
            "docs/overview.md",
            include_str!("../../../site/docs/overview.md"),
        ),
        ("docs/next.md", include_str!("../../../site/docs/next.md")),
        (
            "en/index.md",
            include_str!("../../../docs/demo-en/index.md"),
        ),
        (
            "en/docs/guide.md",
            include_str!("../../../docs/demo-en/docs/guide.md"),
        ),
    ];
    for (document, markdown) in documents {
        let nodes = parse_markdown(markdown).unwrap_or_else(|error| panic!("{document}: {error}"));
        let listed = headings(&nodes);
        assert!(!listed.is_empty(), "{document}");
        let mut ids = Vec::new();
        for (level, id, text) in &listed {
            assert!((1..=6).contains(level), "{document}: level {level}");
            assert!(id.starts_with(ANCHOR_PREFIX), "{document}: {id}");
            assert!(is_anchor_id(id), "{document}: {id}");
            assert!(id.len() <= MAX_ANCHOR_SLUG_CHARS, "{document}: {id}");
            assert!(!ids.contains(id), "{document}: duplicate id {id}");
            assert_eq!(*id, anchor_slug(text), "{document}: {text}");
            ids.push(id.clone());
        }
    }
}

#[test]
fn table_of_contents_matches_the_shipped_guides() {
    for (markdown, expected) in [
        (
            include_str!("../../../site/docs/guide.md"),
            vec!["相対リンク", "画像", "長い表", "長いコード", "原文と目次"],
        ),
        (
            include_str!("../../../docs/demo-en/docs/guide.md"),
            vec!["Add a page"],
        ),
        (
            include_str!("../../../site/index.md"),
            vec![
                "仕組み",
                "表示確認用の要素",
                "コード",
                "画像",
                "生HTMLの扱い",
                "複数ページ",
                "原文と目次",
            ],
        ),
    ] {
        let nodes = parse_markdown(markdown).unwrap();
        let entries = table_of_contents(&nodes);
        let labels: Vec<&str> = entries.iter().map(|entry| entry.label.as_str()).collect();
        assert_eq!(labels, expected);
        for entry in &entries {
            assert!(entry.level == 2 || entry.level == 3, "{}", entry.level);
            assert!(is_anchor_id(&entry.anchor), "{}", entry.anchor);
            assert_eq!(entry.anchor, anchor_slug(&entry.label));
        }
    }
}

#[test]
fn japanese_duplicate_and_symbol_headings_keep_distinct_ids() {
    let nodes = parse_markdown(
        "# 手順\n\n## 設定\n\n### 設定\n\n## !!!\n\n## 設定\n\n## 設定 2\n\n#### 深い\n",
    )
    .unwrap();
    let ids: Vec<String> = headings(&nodes).into_iter().map(|(_, id, _)| id).collect();
    assert_eq!(
        ids,
        vec![
            "h-x624b-x9806".to_string(),
            "h-x8a2d-x5b9a".to_string(),
            "h-x8a2d-x5b9a-2".to_string(),
            EMPTY_HEADING_ANCHOR.to_string(),
            "h-x8a2d-x5b9a-3".to_string(),
            "h-x8a2d-x5b9a-2-2".to_string(),
            "h-x6df1-x3044".to_string(),
        ]
    );
    // Level 1 and level 4 headings keep ids but are not listed.
    let entries = table_of_contents(&nodes);
    assert_eq!(entries.len(), 5);
    assert_eq!(entries[0].anchor, "h-x8a2d-x5b9a");
    assert_eq!(entries[1].level, 3);
}

#[test]
fn ids_ignore_inline_formatting_and_are_repeatable() {
    let source = "## **太字**と`コード`と[リンク](./guide.md)\n";
    let first = parse_markdown(source).unwrap();
    let second = parse_markdown(source).unwrap();
    assert_eq!(first, second, "parsing must be deterministic");
    let (_, id, _) = headings(&first).remove(0);
    assert!(id.starts_with("h-x592a-x5b57"), "{id}");
    assert!(!id.contains("guide"), "{id}");
}

#[test]
fn resolved_heading_links_survive_link_rewriting() {
    let current = DocumentPath::parse("docs/guide.md").unwrap();
    let mut nodes =
        parse_markdown("## 設定\n\n[同じ](#h-x8a2d-x5b9a) [次](./next.md#h-top)\n").unwrap();
    resolve_links(&mut nodes, &current);
    let (_, id, _) = headings(&nodes).remove(0);
    assert_eq!(id, "h-x8a2d-x5b9a");
    let links: Vec<String> = paragraph(&nodes)
        .iter()
        .filter_map(|node| match node {
            Node::Link { href, .. } => Some(href.clone()),
            _ => None,
        })
        .collect();
    assert_eq!(links, vec!["#h-x8a2d-x5b9a", "./?page=docs/next.md#h-top"]);

    // The fragment stays outside the value the viewer fetches.
    let (path, fragment) = links[1].split_once('#').unwrap();
    assert!(is_anchor_id(fragment));
    assert_eq!(
        page_from_search(path.strip_prefix("./").unwrap())
            .unwrap()
            .as_str(),
        "docs/next.md"
    );
}

#[test]
fn the_document_index_still_rejects_fragments() {
    // Phase 4C navigation points at documents; a heading fragment there stays
    // skipped so the list can never add a target the `page` rules reject.
    let entries =
        parse_document_index("## Documents\n\n- [a](./guide.md#h-top)\n- [b](./guide.md)\n");
    assert_eq!(entries.len(), 1);
    assert_eq!(entries[0].path.as_str(), "guide.md");
}

#[test]
fn a_megabyte_of_repeated_headings_stays_bounded() {
    // A hostile document can fill the 1 MiB fetch limit with one repeated
    // heading. Assigning ids must stay linear, so the bound is generous: it
    // fails only if the duplicate handling walks the whole list again
    // (which took over a minute before the per-slug counter was kept).
    let body = "## a\n\n".repeat(1024 * 1024 / 6);
    assert!(body.len() <= 1024 * 1024, "{}", body.len());
    let started = std::time::Instant::now();
    let nodes = parse_markdown(&body).expect("parse");
    let listed = headings(&nodes);
    let elapsed = started.elapsed();
    assert_eq!(listed.len(), body.len() / 6);
    assert_eq!(listed[1].1, "h-a-2");
    assert_eq!(listed[2].1, "h-a-3");
    assert!(elapsed < std::time::Duration::from_secs(20), "{elapsed:?}");
}

/// Links of the first paragraph, after `resolve_links`.
fn paragraph_links(markdown: &str, current: &DocumentPath) -> Vec<String> {
    let mut nodes = parse_markdown(markdown).unwrap();
    resolve_links(&mut nodes, current);
    paragraph(&nodes)
        .iter()
        .filter_map(|node| match node {
            Node::Link { href, .. } => Some(href.clone()),
            _ => None,
        })
        .collect()
}

#[test]
fn a_link_to_the_open_document_with_a_heading_stays_in_the_document() {
    // R1: `./index.md#h-target` used to leave a shell URL, so the click fetched
    // the same article again. The document is already open, so only the
    // fragment may reach the address bar.
    let index = DocumentPath::index();
    for target in ["./index.md", "index.md"] {
        let links = paragraph_links(&format!("[同じ]({target}#h-x76ee-x6b21)\n"), &index);
        assert_eq!(links, vec!["#h-x76ee-x6b21"], "{target}");
    }

    // A path that walks back to the open document is the same document too.
    let guide = DocumentPath::parse("docs/guide.md").unwrap();
    for target in ["./guide.md", "../docs/guide.md", "guide.md"] {
        let links = paragraph_links(&format!("[同じ]({target}#h-top)\n"), &guide);
        assert_eq!(links, vec!["#h-top"], "{target}");
    }

    // Japanese names follow the same rule.
    let japanese = DocumentPath::parse("docs/使い方.md").unwrap();
    let links = paragraph_links("[同じ](./使い方.md#h-x8a2d-x5b9a)\n", &japanese);
    assert_eq!(links, vec!["#h-x8a2d-x5b9a"]);
    let links = paragraph_links("[同じ](%E4%BD%BF%E3%81%84%E6%96%B9.md#h-a)\n", &japanese);
    assert_eq!(links, vec!["#h-a"]);
}

#[test]
fn other_documents_and_fragment_less_links_keep_the_shell_url() {
    // R1: the same-document rule must not swallow the other cases.
    let index = DocumentPath::index();
    assert_eq!(
        paragraph_links("[次](./docs/next.md#h-top)\n", &index),
        vec!["./?page=docs/next.md#h-top"]
    );
    // A link that names the open document without a fragment still asks for a
    // fresh load, which is the behaviour shipped before Phase 4D.
    assert_eq!(
        paragraph_links("[同じ](./index.md)\n", &index),
        vec!["./?page=index.md"]
    );
    // Only generated ids may appear as a fragment, even on the open document.
    assert!(paragraph_links("[壊れた](./index.md#top)\n", &index).is_empty());
    assert!(paragraph_links("[壊れた](./index.md#%E6%97%A5)\n", &index).is_empty());
}
