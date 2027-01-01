use ai1stmd_core::{
    decode_markdown, parse_markdown, sanitize_url, Alignment, DecodeError, Node, ParseError,
    UrlContext, MAX_DOCUMENT_BYTES, MAX_NESTING_DEPTH,
};

// ---------- decoding ----------

#[test]
fn strips_one_leading_bom() {
    let mut bytes = b"\xEF\xBB\xBF".to_vec();
    bytes.extend_from_slice("# 見出し".as_bytes());
    assert_eq!(decode_markdown(&bytes).unwrap(), "# 見出し");
}

#[test]
fn keeps_second_bom_as_text() {
    let mut bytes = b"\xEF\xBB\xBF\xEF\xBB\xBF".to_vec();
    bytes.extend_from_slice(b"title");
    let decoded = decode_markdown(&bytes).unwrap();
    assert!(decoded.starts_with('\u{FEFF}'));
    assert!(decoded.ends_with("title"));
}

#[test]
fn rejects_invalid_utf8() {
    assert_eq!(
        decode_markdown(&[0xFF, 0xFE]),
        Err(DecodeError::InvalidUtf8)
    );
    // Truncated emoji (valid lead byte, missing continuation).
    assert_eq!(
        decode_markdown(&[0xF0, 0x9F]),
        Err(DecodeError::InvalidUtf8)
    );
}

#[test]
fn keeps_japanese_and_emoji() {
    let text = "# 日本語の見出し 🎍\n\n絵文字と本文。";
    assert_eq!(decode_markdown(text.as_bytes()).unwrap(), text);
}

#[test]
fn enforces_size_limit_after_bom_removal() {
    let exact = vec![b'a'; MAX_DOCUMENT_BYTES];
    assert!(decode_markdown(&exact).is_ok());

    let over = vec![b'a'; MAX_DOCUMENT_BYTES + 1];
    assert_eq!(
        decode_markdown(&over),
        Err(DecodeError::TooLarge {
            size: MAX_DOCUMENT_BYTES + 1
        })
    );

    let mut with_bom = b"\xEF\xBB\xBF".to_vec();
    with_bom.extend_from_slice(&exact);
    assert!(decode_markdown(&with_bom).is_ok());
}

// ---------- URL policy: allow ----------

#[test]
fn allows_relative_and_http_links() {
    for url in [
        "docs/guide.md",
        "./a.md#top",
        "../up.md",
        "/assets/file.png",
        "?page=index.md",
        "#section",
        "https://example.com/x",
        "HTTP://EXAMPLE.COM/a?b=1",
    ] {
        assert_eq!(
            sanitize_url(url, UrlContext::Link),
            Some(url.to_string()),
            "link should be allowed: {url}"
        );
    }
}

#[test]
fn allows_relative_images() {
    for url in [
        "flow.svg",
        "./a/b.png",
        "/assets/x.png",
        "../img/y.jpg",
        "%E6%97%A5%E6%9C%AC.png",
    ] {
        assert_eq!(
            sanitize_url(url, UrlContext::Image),
            Some(url.to_string()),
            "image should be allowed: {url}"
        );
    }
}

// ---------- URL policy: deny ----------

#[test]
fn denies_dangerous_or_unknown_link_schemes() {
    for url in [
        "javascript:alert(1)",
        "JaVaScRiPt:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
        "file:///etc/passwd",
        "mailto:a@example.org",
        "ftp://example.org/x",
        "java%73cript:alert(1)",
        "%6A%61vascript:alert(1)",
        "https:",
        "https:///path",
        "https:\\\\evil.example\\x",
        "//evil.example/x",
        "\\\\evil.example\\x",
    ] {
        assert_eq!(
            sanitize_url(url, UrlContext::Link),
            None,
            "link should be denied: {url}"
        );
    }
}

#[test]
fn denies_external_or_encoded_images() {
    for url in [
        "https://example.com/x.png",
        "//cdn.example.com/x.png",
        "data:image/png;base64,AAAA",
        "flow%2F..%2Fx.png",
        "flow%5Cx.png",
        "%252e%252e/x.png",
        "%zz.png",
        "%",
        "a%2",
        "%FF.png",
        "%C2%80.png",
    ] {
        assert_eq!(
            sanitize_url(url, UrlContext::Image),
            None,
            "image should be denied: {url}"
        );
    }
}

#[test]
fn denies_whitespace_controls_and_backslashes() {
    for url in [
        "",
        " ",
        "https://exa mple.com/x",
        "a\tb.md",
        "a\nb.md",
        "a\u{0}b.md",
        "a\u{7f}b.md",
        "dir\\file.md",
    ] {
        assert_eq!(
            sanitize_url(url, UrlContext::Link),
            None,
            "link should be denied: {url:?}"
        );
    }
}

// ---------- parsing ----------

fn first_paragraph(nodes: &[Node]) -> Vec<Node> {
    nodes
        .iter()
        .find_map(|node| match node {
            Node::Paragraph(children) => Some(children.clone()),
            _ => None,
        })
        .expect("paragraph")
}

#[test]
fn parses_headings_and_inline_elements() {
    let nodes = parse_markdown("# Title\n\n**bold** *em* ~~strike~~ `code`\n").unwrap();
    match &nodes[0] {
        Node::Heading {
            level,
            id,
            children,
        } => {
            assert_eq!(*level, 1);
            assert_eq!(id, "h-title");
            assert_eq!(children, &vec![Node::Text("Title".into())]);
        }
        other => panic!("expected heading, got {other:?}"),
    }
    let paragraph = first_paragraph(&nodes);
    assert!(matches!(paragraph[0], Node::Strong(_)));
    assert!(matches!(paragraph[2], Node::Emphasis(_)));
    assert!(matches!(paragraph[4], Node::Strikethrough(_)));
    assert_eq!(paragraph[6], Node::Code("code".into()));
}

#[test]
fn parses_gfm_table_with_alignment() {
    let markdown = "| left | center | right |\n| :-- | :-: | --: |\n| 1 | 2 | 3 |\n";
    let nodes = parse_markdown(markdown).unwrap();
    match &nodes[0] {
        Node::Table {
            alignments,
            head,
            rows,
        } => {
            assert_eq!(
                alignments,
                &vec![Alignment::Left, Alignment::Center, Alignment::Right]
            );
            assert_eq!(head.len(), 1);
            assert_eq!(head[0].len(), 3);
            assert_eq!(head[0][0], vec![Node::Text("left".into())]);
            assert_eq!(rows.len(), 1);
            assert_eq!(rows[0][2], vec![Node::Text("3".into())]);
        }
        other => panic!("expected table, got {other:?}"),
    }
}

#[test]
fn parses_task_list_markers() {
    let nodes = parse_markdown("- [x] done\n- [ ] todo\n").unwrap();
    match &nodes[0] {
        Node::List { items, ordered, .. } => {
            assert!(!ordered);
            assert_eq!(items.len(), 2);
            assert!(task_state(&items[0]));
            assert!(!task_state(&items[1]));
        }
        other => panic!("expected list, got {other:?}"),
    }
}

fn task_state(item: &[Node]) -> bool {
    match &item[0] {
        Node::TaskMarker(state) => *state,
        Node::Paragraph(children) => match &children[0] {
            Node::TaskMarker(state) => *state,
            other => panic!("expected task marker, got {other:?}"),
        },
        other => panic!("expected task marker, got {other:?}"),
    }
}

fn paragraphs(item: &[Node]) -> Vec<Vec<Node>> {
    item.iter()
        .filter_map(|node| match node {
            Node::Paragraph(children) => Some(children.clone()),
            _ => None,
        })
        .collect()
}

#[test]
fn keeps_both_paragraphs_of_an_ordered_item() {
    let nodes = parse_markdown("1. first\n\n   second\n").unwrap();
    match &nodes[0] {
        Node::List {
            ordered: true,
            items,
            ..
        } => {
            let paragraphs = paragraphs(&items[0]);
            assert_eq!(paragraphs.len(), 2, "items: {:?}", items[0]);
            assert_eq!(paragraphs[0], vec![Node::Text("first".into())]);
            assert_eq!(paragraphs[1], vec![Node::Text("second".into())]);
        }
        other => panic!("expected ordered list, got {other:?}"),
    }
}

#[test]
fn keeps_both_paragraphs_of_a_bullet_item() {
    let nodes = parse_markdown("- first\n\n  second\n").unwrap();
    match &nodes[0] {
        Node::List {
            ordered: false,
            items,
            ..
        } => {
            let paragraphs = paragraphs(&items[0]);
            assert_eq!(paragraphs.len(), 2, "items: {:?}", items[0]);
            assert_eq!(paragraphs[0], vec![Node::Text("first".into())]);
            assert_eq!(paragraphs[1], vec![Node::Text("second".into())]);
        }
        other => panic!("expected bullet list, got {other:?}"),
    }
}

#[test]
fn tight_list_items_stay_inline() {
    let nodes = parse_markdown("- a\n- b\n").unwrap();
    match &nodes[0] {
        Node::List { items, .. } => {
            // pulldown-cmark does not wrap tight item content in paragraphs.
            assert_eq!(items[0], vec![Node::Text("a".into())]);
            assert_eq!(items[1], vec![Node::Text("b".into())]);
        }
        other => panic!("expected list, got {other:?}"),
    }
}

#[test]
fn parses_fenced_code_block_and_language() {
    let nodes = parse_markdown("```rust\nfn main() {}\n```\n").unwrap();
    assert_eq!(
        nodes[0],
        Node::CodeBlock {
            lang: Some("rust".into()),
            text: "fn main() {}\n".into(),
        }
    );
}

#[test]
fn renders_raw_html_as_text() {
    let nodes = parse_markdown("<script>alert(1)</script>\n\nhello <b>world</b>\n").unwrap();
    let mut texts = String::new();
    fn collect(nodes: &[Node], out: &mut String) {
        for node in nodes {
            match node {
                Node::Text(text) => out.push_str(text),
                Node::Paragraph(children) => collect(children, out),
                other => panic!("unexpected element: {other:?}"),
            }
        }
    }
    collect(&nodes, &mut texts);
    assert!(texts.contains("<script>alert(1)</script>"));
    assert!(texts.contains("hello <b>world</b>"));
    // Raw HTML stays as literal top-level text; no elements are created.
    assert!(nodes
        .iter()
        .all(|node| matches!(node, Node::Paragraph(_) | Node::Text(_))));
}

#[test]
fn drops_link_element_but_keeps_text_for_denied_url() {
    let nodes = parse_markdown("[click](javascript:alert(1))\n").unwrap();
    let paragraph = first_paragraph(&nodes);
    assert_eq!(paragraph, vec![Node::Text("click".into())]);
}

#[test]
fn keeps_allowed_link_and_image_elements() {
    let nodes = parse_markdown("[site](https://example.com) ![logo](./logo.png)\n").unwrap();
    let paragraph = first_paragraph(&nodes);
    match &paragraph[0] {
        Node::Link { href, children, .. } => {
            assert_eq!(href, "https://example.com");
            assert_eq!(children, &vec![Node::Text("site".into())]);
        }
        other => panic!("expected link, got {other:?}"),
    }
    match &paragraph[2] {
        Node::Image { src, alt, .. } => {
            assert_eq!(src, "./logo.png");
            assert_eq!(alt, "logo");
        }
        other => panic!("expected image, got {other:?}"),
    }
}

#[test]
fn drops_external_image_but_keeps_alt_text() {
    let nodes = parse_markdown("![alt text](https://evil.example/x.png)\n").unwrap();
    let paragraph = first_paragraph(&nodes);
    assert_eq!(paragraph, vec![Node::Text("alt text".into())]);
}

#[test]
fn rejected_outer_image_keeps_only_plain_alt_text() {
    let nodes = parse_markdown("![![nested](local.png)](https://example.org/x.png)\n").unwrap();
    let paragraph = first_paragraph(&nodes);
    assert_eq!(paragraph, vec![Node::Text("nested".into())]);
}

#[test]
fn rejected_image_with_emphasis_alt_becomes_plain_text() {
    let nodes = parse_markdown("![**alt**](https://example.org/x.png)\n").unwrap();
    let paragraph = first_paragraph(&nodes);
    assert_eq!(paragraph, vec![Node::Text("alt".into())]);
}

#[test]
fn rejects_documents_deeper_than_limit() {
    let allowed = format!("{}leaf\n", "> ".repeat(MAX_NESTING_DEPTH - 1));
    assert!(parse_markdown(&allowed).is_ok());

    let too_deep = format!("{}leaf\n", "> ".repeat(MAX_NESTING_DEPTH));
    assert_eq!(
        parse_markdown(&too_deep),
        Err(ParseError::TooDeep {
            limit: MAX_NESTING_DEPTH
        })
    );
}

#[test]
fn shipped_sample_document_parses() {
    let markdown = include_str!("../../../site/index.md");
    let nodes = parse_markdown(markdown).expect("sample document should parse");

    fn contains_image(nodes: &[Node]) -> bool {
        nodes.iter().any(|node| match node {
            Node::Image { src, .. } => src == "./assets/flow.svg",
            Node::Heading { children, .. }
            | Node::Paragraph(children)
            | Node::BlockQuote(children)
            | Node::Emphasis(children)
            | Node::Strong(children)
            | Node::Strikethrough(children)
            | Node::Link { children, .. } => contains_image(children),
            Node::List { items, .. } => items.iter().any(|item| contains_image(item)),
            Node::Table { head, rows, .. } => head
                .iter()
                .chain(rows.iter())
                .any(|row| row.iter().any(|cell| contains_image(cell))),
            _ => false,
        })
    }

    assert!(nodes.iter().any(|node| matches!(node, Node::Table { .. })));
    assert!(contains_image(&nodes));
}
