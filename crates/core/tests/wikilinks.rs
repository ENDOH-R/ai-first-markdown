//! Phase 6A: `[[…]]` references, and the Markdown they must not disturb.
//!
//! An accepted reference names a document below the deployment base, so the
//! link is the same `./?page=…` shell URL from every article. Every other
//! spelling has to survive as the characters the author wrote, and the pages
//! that do not opt in must parse exactly as before.

use ai1stmd_core::{
    anchor_slug, parse_markdown, parse_markdown_with, resolve_links, DocumentPath, Node,
    ParseOptions,
};

const WIKILINKS: ParseOptions = ParseOptions { wikilinks: true };

fn parsed(markdown: &str) -> Vec<Node> {
    parse_markdown_with(markdown, WIKILINKS).expect("wikilinks should parse")
}

/// Visible text of a node list, so "kept as written" is one comparison.
fn text(nodes: &[Node]) -> String {
    let mut out = String::new();
    for node in nodes {
        match node {
            Node::Text(value) | Node::Code(value) | Node::CodeBlock { text: value, .. } => {
                out.push_str(value)
            }
            Node::SoftBreak | Node::HardBreak => out.push('\n'),
            Node::Heading { children, .. }
            | Node::Paragraph(children)
            | Node::BlockQuote(children)
            | Node::Emphasis(children)
            | Node::Strong(children)
            | Node::Strikethrough(children)
            | Node::Link { children, .. }
            | Node::WikiLink { children, .. } => out.push_str(&text(children)),
            Node::Image { alt, .. } => out.push_str(alt),
            Node::List { items, .. } => {
                for item in items {
                    out.push_str(&text(item));
                }
            }
            Node::Table { head, rows, .. } => {
                for row in head.iter().chain(rows.iter()) {
                    for cell in row {
                        out.push_str(&text(cell));
                    }
                }
            }
            Node::Rule | Node::TaskMarker(_) => {}
        }
    }
    out
}

/// Every wikilink in the tree as `(href, label)`.
fn wikilinks(nodes: &[Node]) -> Vec<(String, String)> {
    let mut found = Vec::new();
    collect(nodes, &mut found);
    found
}

fn collect(nodes: &[Node], found: &mut Vec<(String, String)>) {
    for node in nodes {
        match node {
            Node::WikiLink { href, children } => {
                assert_eq!(
                    children.len(),
                    1,
                    "a wikilink label is one plain text node: {children:?}"
                );
                assert!(
                    matches!(children[0], Node::Text(_)),
                    "a wikilink label is plain text: {children:?}"
                );
                found.push((href.clone(), text(children)));
            }
            Node::Heading { children, .. }
            | Node::Paragraph(children)
            | Node::BlockQuote(children)
            | Node::Emphasis(children)
            | Node::Strong(children)
            | Node::Strikethrough(children)
            | Node::Link { children, .. } => collect(children, found),
            Node::List { items, .. } => {
                for item in items {
                    collect(item, found);
                }
            }
            Node::Table { head, rows, .. } => {
                for row in head.iter().chain(rows.iter()) {
                    for cell in row {
                        collect(cell, found);
                    }
                }
            }
            _ => {}
        }
    }
}

fn has_image(nodes: &[Node]) -> bool {
    nodes.iter().any(|node| match node {
        Node::Image { .. } => true,
        Node::Heading { children, .. }
        | Node::Paragraph(children)
        | Node::BlockQuote(children)
        | Node::Emphasis(children)
        | Node::Strong(children)
        | Node::Strikethrough(children)
        | Node::Link { children, .. }
        | Node::WikiLink { children, .. } => has_image(children),
        Node::List { items, .. } => items.iter().any(|item| has_image(item)),
        _ => false,
    })
}

#[test]
fn accepted_references_become_document_links() {
    let nodes = parsed(
        "[[docs/guide]] [[docs/guide.md]] [[docs/guide|使い方]] [[docs/使い方]] [[index.md]]",
    );
    assert_eq!(
        wikilinks(&nodes),
        vec![
            (
                "./?page=docs/guide.md".to_string(),
                "docs/guide".to_string()
            ),
            (
                "./?page=docs/guide.md".to_string(),
                "docs/guide.md".to_string()
            ),
            ("./?page=docs/guide.md".to_string(), "使い方".to_string()),
            (
                "./?page=docs/%E4%BD%BF%E3%81%84%E6%96%B9.md".to_string(),
                "docs/使い方".to_string()
            ),
            ("./?page=index.md".to_string(), "index.md".to_string()),
        ]
    );
}

#[test]
fn encoded_names_are_decoded_once() {
    let nodes = parsed("[[docs/%E4%BE%8B]] [[docs/guide%2Emd]]");
    assert_eq!(
        wikilinks(&nodes),
        vec![
            (
                "./?page=docs/%E4%BE%8B.md".to_string(),
                "docs/%E4%BE%8B".to_string()
            ),
            (
                "./?page=docs/guide.md".to_string(),
                "docs/guide%2Emd".to_string()
            ),
        ]
    );
}

#[test]
fn alias_markup_and_code_become_plain_text() {
    let nodes = parsed("[[docs/guide|**使い方**]] [[docs/guide|`コード`]] [[docs/guide|_強調_]]");
    assert_eq!(
        wikilinks(&nodes),
        vec![
            ("./?page=docs/guide.md".to_string(), "使い方".to_string()),
            ("./?page=docs/guide.md".to_string(), "コード".to_string()),
            ("./?page=docs/guide.md".to_string(), "強調".to_string()),
        ]
    );
}

#[test]
fn a_wikilink_never_holds_another_element() {
    // The alias is plain text, so a link, an image or emphasis written inside
    // the alias cannot survive as a child of the generated link.
    for source in [
        "[[docs/guide|**a**]]",
        "[[docs/guide|`a`]]",
        "[[docs/guide|a<br>]]",
        "[[docs/guide|[[docs/other.md]]]]",
        "[[docs/guide|[a](docs/other.md)]]",
    ] {
        let mut nodes = parsed(source);
        resolve_links(&mut nodes, &DocumentPath::index());
        for node in &nodes {
            if let Node::Paragraph(children) = node {
                for child in children {
                    if let Node::WikiLink { children, .. } = child {
                        assert!(
                            children.iter().all(|child| matches!(child, Node::Text(_))),
                            "{source}: {children:?}"
                        );
                    }
                }
            }
        }
        // Whatever the parser decided, nothing may nest a link inside a link.
        assert!(!nests_link(nodes.as_slice()), "{source}");
    }
}

fn nests_link(nodes: &[Node]) -> bool {
    fn walk(nodes: &[Node], inside_link: bool) -> bool {
        nodes.iter().any(|node| match node {
            Node::WikiLink { children, .. } | Node::Link { children, .. } => {
                inside_link || walk(children, true)
            }
            Node::Heading { children, .. }
            | Node::Paragraph(children)
            | Node::BlockQuote(children)
            | Node::Emphasis(children)
            | Node::Strong(children)
            | Node::Strikethrough(children) => walk(children, inside_link),
            Node::List { items, .. } => items.iter().any(|item| walk(item, inside_link)),
            _ => false,
        })
    }
    walk(nodes, false)
}

#[test]
fn refused_references_keep_the_written_text() {
    for source in [
        // A root document must write `.md`; another suffix names another file.
        "[[guide]]",
        "[[docs/flow.svg]]",
        "[[docs/guide.MD]]",
        "[[docs/guide.]]",
        // Absolute, escaping, external and scheme targets.
        "[[/index.md]]",
        "[[//example.org/index.md]]",
        "[[../index.md]]",
        "[[docs/../index.md]]",
        "[[docs/./index.md]]",
        "[[https://example.com/index.md]]",
        "[[mailto:a@example.com]]",
        // Query, fragment, control characters and encoded separators.
        "[[docs/guide.md?x=1]]",
        "[[docs/guide.md#h-top]]",
        "[[docs/g uide.md]]",
        "[[docs/g\\u{7f}ide.md]]",
        "[[docs/a%2Fb.md]]",
        "[[docs/a%5Cb.md]]",
        "[[docs/%2e%2e/index.md]]",
        "[[docs/%252e%252e/index.md]]",
        "[[docs\\guide.md]]",
        "[[docs/😀.md]]",
        "[[docs/・.md]]",
        // Ambiguous alias.
        "[[docs/guide.md|]]",
        "[[docs/guide| ]]",
        "[[docs/guide|a|b]]",
        // Empty target.
        "[[]]",
        "[[ ]]",
    ] {
        let nodes = parsed(source);
        assert_eq!(wikilinks(&nodes), Vec::new(), "no link for {source}");
        assert_eq!(text(&nodes), source, "kept as written: {source}");
        assert!(!has_image(&nodes), "no image for {source}");
    }
}

#[test]
fn embeds_stay_text() {
    for source in ["![[docs/guide.md]]", "![[docs/guide|使い方]]", "![[a]]"] {
        let nodes = parsed(source);
        assert_eq!(wikilinks(&nodes), Vec::new(), "{source}");
        assert_eq!(text(&nodes), source, "{source}");
        assert!(!has_image(&nodes), "{source}");
    }
}

#[test]
fn code_and_escapes_are_left_to_markdown() {
    let nodes = parsed("`[[docs/guide.md]]`");
    assert_eq!(
        nodes,
        vec![Node::Paragraph(vec![Node::Code(
            "[[docs/guide.md]]".into()
        )])]
    );

    let nodes = parsed("\\[[docs/guide.md]]");
    assert_eq!(wikilinks(&nodes), Vec::new());
    assert_eq!(text(&nodes), "[[docs/guide.md]]");

    // Raw HTML is text in this viewer, so a reference inside it stays text.
    let nodes = parsed("<div>[[docs/guide.md]]</div>\n");
    assert_eq!(wikilinks(&nodes), Vec::new());
    assert!(text(&nodes).contains("[[docs/guide.md]]"));
}

#[test]
fn references_inside_blocks_stay_links() {
    let nodes = parsed(
        "## [[docs/guide.md]]\n\n- [[docs/overview.md]]\n\n\
         | a |\n| --- |\n| [[docs/next.md]] |\n\n> [[docs/guide|使い方]]\n",
    );
    assert_eq!(
        wikilinks(&nodes),
        vec![
            (
                "./?page=docs/guide.md".to_string(),
                "docs/guide.md".to_string()
            ),
            (
                "./?page=docs/overview.md".to_string(),
                "docs/overview.md".to_string()
            ),
            (
                "./?page=docs/next.md".to_string(),
                "docs/next.md".to_string()
            ),
            ("./?page=docs/guide.md".to_string(), "使い方".to_string()),
        ]
    );
    // The heading id follows the visible text, like every other heading.
    match &nodes[0] {
        Node::Heading { id, .. } => assert_eq!(id, &anchor_slug("docs/guide.md")),
        other => panic!("expected heading, got {other:?}"),
    }
}

#[test]
fn a_reference_does_not_follow_the_open_document() {
    // `docs/guide.md` means the deployed `docs/guide.md` even from a deeper
    // folder, while a Markdown link is still relative to the article.
    let mut nodes = parsed("[[docs/guide.md]] [rel](./guide.md)");
    resolve_links(
        &mut nodes,
        &DocumentPath::parse("docs/deep/hub.md").unwrap(),
    );
    assert_eq!(
        wikilinks(&nodes),
        vec![(
            "./?page=docs/guide.md".to_string(),
            "docs/guide.md".to_string()
        )]
    );
    let relative: Vec<&str> = nodes
        .iter()
        .filter_map(|node| match node {
            Node::Paragraph(children) => Some(children),
            _ => None,
        })
        .flatten()
        .filter_map(|child| match child {
            Node::Link { href, .. } => Some(href.as_str()),
            _ => None,
        })
        .collect();
    assert_eq!(relative, vec!["./?page=docs/deep/guide.md"]);

    // A wikilink is already the shell URL, so a second pass leaves it alone.
    let mut again = parsed("[[docs/guide.md]]");
    resolve_links(&mut again, &DocumentPath::parse("docs/other.md").unwrap());
    let once = again.clone();
    resolve_links(&mut again, &DocumentPath::parse("docs/other.md").unwrap());
    assert_eq!(again, once);
}

#[test]
fn resolves_japanese_references_once() {
    let mut nodes = parsed("[[ガイド/使い方]]");
    resolve_links(&mut nodes, &DocumentPath::index());
    assert_eq!(
        wikilinks(&nodes),
        vec![(
            "./?page=%E3%82%AC%E3%82%A4%E3%83%89/%E4%BD%BF%E3%81%84%E6%96%B9.md".to_string(),
            "ガイド/使い方".to_string()
        )]
    );
}

#[test]
fn disabled_wikilinks_parse_like_plain_markdown() {
    let source = "[[docs/guide.md]] [[docs/guide|使い方]] ![[a]] [link](./next.md) `[[code]]`";
    let default = parse_markdown(source).unwrap();
    assert_eq!(
        default,
        parse_markdown_with(source, ParseOptions::default()).unwrap()
    );
    assert_eq!(wikilinks(&default), Vec::new());
    assert_eq!(
        text(&default),
        "[[docs/guide.md]] [[docs/guide|使い方]] ![[a]] link [[code]]"
    );
}

#[test]
fn enabling_wikilinks_keeps_standard_markdown() {
    let source = "[link](./next.md) ![alt](./a.svg) **strong** `code` <b>raw</b>\n\n\
                  | a | b |\n| --- | --- |\n| 1 | 2 |\n";
    assert_eq!(parse_markdown(source).unwrap(), parsed(source));
}

#[test]
fn deep_nesting_still_reports_the_limit() {
    use ai1stmd_core::{ParseError, MAX_NESTING_DEPTH};
    let allowed = format!("{}[[docs/guide.md]]\n", "> ".repeat(MAX_NESTING_DEPTH - 3));
    assert!(parse_markdown_with(&allowed, WIKILINKS).is_ok());
    let too_deep = format!("{}[[docs/guide.md]]\n", "> ".repeat(MAX_NESTING_DEPTH));
    assert_eq!(
        parse_markdown_with(&too_deep, WIKILINKS),
        Err(ParseError::TooDeep {
            limit: MAX_NESTING_DEPTH
        })
    );
}
