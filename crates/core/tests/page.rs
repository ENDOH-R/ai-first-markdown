use ai1stmd_core::{
    is_anchor_id, page_from_search, parse_markdown, resolve_links, sanitize_url, DocumentPath,
    Node, PageError, UrlContext,
};

fn parse_path(raw: &str) -> Result<DocumentPath, PageError> {
    DocumentPath::parse(raw)
}

#[test]
fn accepts_simple_and_nested_documents() {
    for raw in [
        "index.md",
        "docs/guide.md",
        "a/b/c.md",
        "a-b_c.1.md",
        "a..b.md",
        "0.md",
        "_draft.md",
        "使い方.md",
        "docs/使い方.md",
        "ガイド/概要.md",
        "コーヒー.md",
        "漢字とひらがなとカタカナ.md",
        "_下書き.md",
        "2章.md",
    ] {
        let path = parse_path(raw).unwrap_or_else(|error| panic!("{raw}: {error}"));
        assert_eq!(path.as_str(), raw);
    }
}

#[test]
fn rejects_invalid_document_paths() {
    let cases = [
        ("", PageError::EmptyValue),
        ("/index.md", PageError::EmptySegment),
        ("//example.org/a.md", PageError::EmptySegment),
        ("docs//guide.md", PageError::EmptySegment),
        ("docs/", PageError::EmptySegment),
        ("../x.md", PageError::DotSegment),
        ("docs/../x.md", PageError::DotSegment),
        ("./x.md", PageError::DotSegment),
        (".hidden.md", PageError::InvalidSegment),
        ("docs/guide", PageError::NotMarkdown),
        ("docs/guide.MD", PageError::NotMarkdown),
        ("docs/a b.md", PageError::InvalidSegment),
        ("docs/a?b.md", PageError::InvalidSegment),
        ("docs/a#b.md", PageError::InvalidSegment),
        ("docs\\guide.md", PageError::Backslash),
        ("docs/a\tb.md", PageError::ControlCharacter),
        ("docs/%FF.md", PageError::InvalidUtf8),
        ("docs/%E4%BD.md", PageError::InvalidUtf8),
        ("docs/%C2%80.md", PageError::ControlCharacter),
        ("docs/😀.md", PageError::InvalidSegment),
        ("docs/・.md", PageError::InvalidSegment),
        ("docs/か\u{3099}.md", PageError::InvalidSegment),
        ("docs/日本語 名前.md", PageError::InvalidSegment),
        ("docs/％.md", PageError::InvalidSegment),
        ("docs/%E3%80%80.md", PageError::InvalidSegment),
        ("docs/%E2%80%8B.md", PageError::InvalidSegment),
        ("docs/привет.md", PageError::InvalidSegment),
        ("docs/a%2Fb.md", PageError::EncodedSeparator),
        ("docs/a%5Cb.md", PageError::EncodedSeparator),
        ("docs/%2e%2e/x.md", PageError::DotSegment),
        ("docs/%252e%252e/x.md", PageError::EncodedResidualPercent),
        ("docs/%ZZ.md", PageError::InvalidPercent),
        ("docs/a%2.md", PageError::InvalidPercent),
    ];
    for (raw, expected) in cases {
        assert_eq!(parse_path(raw), Err(expected), "case {raw:?}");
    }
}

#[test]
fn japanese_values_decode_and_reencode_per_segment() {
    let encoded = "docs/%E4%BD%BF%E3%81%84%E6%96%B9.md";
    let path = parse_path(encoded).expect("encoded Japanese name");
    assert_eq!(path.as_str(), "docs/使い方.md");
    assert_eq!(path.to_url(), encoded);
    assert_eq!(
        parse_path("docs/使い方.md").unwrap().as_str(),
        "docs/使い方.md"
    );
    assert_eq!(
        page_from_search("?page=docs/使い方.md&x=1")
            .unwrap()
            .as_str(),
        "docs/使い方.md"
    );
    assert_eq!(
        page_from_search("?%70age=docs/%E4%BD%BF%E3%81%84%E6%96%B9.md")
            .unwrap()
            .to_url(),
        encoded
    );
}

#[test]
fn generated_links_encode_japanese_names() {
    let nodes = resolved(
        "[次](./使い方.md) ![図](../assets/図.svg)",
        "docs/ガイド.md",
    );
    let paragraph = paragraph(&nodes);
    let hrefs: Vec<&str> = paragraph
        .iter()
        .filter_map(|node| match node {
            Node::Link { href, .. } => Some(href.as_str()),
            _ => None,
        })
        .collect();
    assert_eq!(hrefs, vec!["./?page=docs/%E4%BD%BF%E3%81%84%E6%96%B9.md"]);
    let images: Vec<&str> = paragraph
        .iter()
        .filter_map(|node| match node {
            Node::Image { src, .. } => Some(src.as_str()),
            _ => None,
        })
        .collect();
    assert_eq!(images, vec!["assets/%E5%9B%B3.svg"]);
    assert_eq!(
        parse_path("docs/使い方.md").unwrap().to_url(),
        "docs/%E4%BD%BF%E3%81%84%E6%96%B9.md"
    );
}

#[test]
fn japanese_parent_references_inside_the_base_stay_links() {
    let nodes = resolved("[上](../使い方.md)", "docs/ガイド.md");
    assert_eq!(
        link_href(&nodes).as_deref(),
        Some("./?page=%E4%BD%BF%E3%81%84%E6%96%B9.md")
    );
}

#[test]
fn japanese_references_must_stay_inside_the_base() {
    for markdown in ["[外](../../使い方.md)", "![外](../../画像.png)"] {
        let nodes = resolved(markdown, "docs/ガイド.md");
        assert!(
            paragraph(&nodes)
                .iter()
                .all(|node| !matches!(node, Node::Link { .. } | Node::Image { .. })),
            "unexpected link or image for {markdown}"
        );
    }
}

#[test]
fn rejects_japanese_references_outside_the_rules() {
    // The same character rules apply to body references, so a Japanese name is
    // accepted only when it would also be accepted in the `page` value.
    for markdown in [
        "[space](./日本語 名前.md)",
        "[combining](./か\u{3099}.md)",
        "[encoded separator](./日本語%2Fメモ.md)",
        "[invalid utf8](./%FF.md)",
        "![invalid utf8](./図%FF.png)",
        "![combining](./か\u{3099}.png)",
    ] {
        let nodes = resolved(markdown, "docs/guide.md");
        let paragraph = paragraph(&nodes);
        assert!(
            paragraph
                .iter()
                .all(|node| !matches!(node, Node::Link { .. } | Node::Image { .. })),
            "unexpected link or image for {markdown}: {paragraph:?}"
        );
    }
    // A name is never normalized, so the decomposed spelling stays a different
    // file and is rejected instead of being rewritten to the composed one.
    assert_eq!(
        parse_path("docs/か\u{3099}.md"),
        Err(PageError::InvalidSegment)
    );
}

fn expected_error(token: &str) -> PageError {
    match token {
        "empty-value" => PageError::EmptyValue,
        "empty-segment" => PageError::EmptySegment,
        "dot-segment" => PageError::DotSegment,
        "invalid-segment" => PageError::InvalidSegment,
        "not-markdown" => PageError::NotMarkdown,
        "invalid-percent" => PageError::InvalidPercent,
        "encoded-separator" => PageError::EncodedSeparator,
        "encoded-residual-percent" => PageError::EncodedResidualPercent,
        "backslash" => PageError::Backslash,
        "control-character" => PageError::ControlCharacter,
        "invalid-utf8" => PageError::InvalidUtf8,
        other => panic!("unknown reason token {other:?}"),
    }
}

#[test]
fn shared_page_cases_match_the_distribution_checker() {
    // scripts/package.py checks the same file, so the shell checker and the
    // viewer cannot drift. Phase 4B extends this file with Japanese filenames.
    let cases = include_str!("../../../tests/page_cases.txt");
    let mut checked = 0;
    for (number, line) in cases.lines().enumerate() {
        if line.trim().is_empty() || line.starts_with('#') {
            continue;
        }
        let fields: Vec<&str> = line.split('\t').collect();
        assert_eq!(fields.len(), 3, "line {}: {line:?}", number + 1);
        let (verdict, value, expected) = (fields[0], fields[1], fields[2]);
        match verdict {
            "allow" => {
                let path = parse_path(value)
                    .unwrap_or_else(|error| panic!("line {}: {value:?}: {error}", number + 1));
                assert_eq!(path.as_str(), expected, "line {}: {value:?}", number + 1);
            }
            "deny" => assert_eq!(
                parse_path(value),
                Err(expected_error(expected)),
                "line {}: {value:?}",
                number + 1
            ),
            other => panic!("line {}: unknown verdict {other:?}", number + 1),
        }
        checked += 1;
    }
    assert!(checked >= 30, "only {checked} shared cases");
}

#[test]
fn page_search_defaults_to_index() {
    assert_eq!(page_from_search("").unwrap().as_str(), "index.md");
    assert_eq!(page_from_search("?").unwrap().as_str(), "index.md");
    assert_eq!(
        page_from_search("?page=index.md").unwrap().as_str(),
        "index.md"
    );
    assert_eq!(
        page_from_search("?page=docs/guide.md&x=1")
            .unwrap()
            .as_str(),
        "docs/guide.md"
    );
    assert_eq!(
        page_from_search("?%70age=docs/guide.md").unwrap().as_str(),
        "docs/guide.md"
    );
    assert_eq!(
        page_from_search("?foo=%ZZ&page=index.md").unwrap().as_str(),
        "index.md"
    );
}

#[test]
fn page_search_rejects_invalid_values_without_fallback() {
    let cases = [
        ("?page=", PageError::EmptyValue),
        ("?page", PageError::EmptyValue),
        ("?page=a.md&page=b.md", PageError::Duplicate),
        ("?page=a.md&%70age=b.md", PageError::Duplicate),
        ("?page=//example.org/a.md", PageError::EmptySegment),
        ("?page=../x.md", PageError::DotSegment),
        ("?page=%2e%2e/x.md", PageError::DotSegment),
        ("?page=%252e%252e/x.md", PageError::EncodedResidualPercent),
        ("?page=a%2Fb.md", PageError::EncodedSeparator),
        ("?page=a%5Cb.md", PageError::EncodedSeparator),
        ("?page=%ZZ.md", PageError::InvalidPercent),
    ];
    for (search, expected) in cases {
        assert_eq!(page_from_search(search), Err(expected), "case {search:?}");
    }
}

fn resolved(markdown: &str, document: &str) -> Vec<Node> {
    let current = DocumentPath::parse(document).unwrap();
    let mut nodes = parse_markdown(markdown).unwrap();
    resolve_links(&mut nodes, &current);
    nodes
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

fn link_href(nodes: &[Node]) -> Option<String> {
    paragraph(nodes).iter().find_map(|node| match node {
        Node::Link { href, .. } => Some(href.clone()),
        _ => None,
    })
}

#[test]
fn sanitize_url_is_only_the_first_stage_of_the_document_contract() {
    let page = DocumentPath::parse("docs/audit.md").unwrap();
    for raw in [
        "/assets/file.png",
        "?page=index.md",
        "#section",
        "./next.md",
        "https://example.com/x",
    ] {
        assert_eq!(
            sanitize_url(raw, UrlContext::Link),
            Some(raw.to_string()),
            "stage 1 link: {raw}"
        );
    }
    assert_eq!(
        sanitize_url("/assets/x.png", UrlContext::Image),
        Some("/assets/x.png".to_string())
    );

    // Stage 1 still stores those accepted forms in the tree. Only stage 2,
    // against the open document, decides whether they survive as links.
    let mut nodes =
        parse_markdown("[root](/assets/file.png) [query](?page=index.md) [fragment](#section)")
            .unwrap();
    assert!(paragraph(&nodes)
        .iter()
        .any(|node| matches!(node, Node::Link { .. })));
    resolve_links(&mut nodes, &page);
    let children = paragraph(&nodes);
    assert!(!children
        .iter()
        .any(|node| matches!(node, Node::Link { .. })));
    for text in ["root", "query", "fragment"] {
        assert!(children
            .iter()
            .any(|node| matches!(node, Node::Text(value) if value == text)));
    }
}

#[test]
fn resolve_links_applies_the_document_rules_after_sanitize_url() {
    let nodes = resolved(
        "[root](/assets/file.png) [query](?page=index.md) [fragment](#section) \
         [doc](./next.md) [web](https://example.com/x) \
         ![image](/assets/x.png) ![local](flow.svg)",
        "docs/audit.md",
    );
    let children = paragraph(&nodes);
    let links: Vec<(&str, &str)> = children
        .iter()
        .filter_map(|node| match node {
            Node::Link { href, children, .. } => match children.as_slice() {
                [Node::Text(text)] => Some((text.as_str(), href.as_str())),
                _ => None,
            },
            _ => None,
        })
        .collect();
    assert_eq!(
        links,
        vec![
            ("doc", "./?page=docs/next.md"),
            ("web", "https://example.com/x")
        ]
    );
    let images: Vec<(&str, &str)> = children
        .iter()
        .filter_map(|node| match node {
            Node::Image { src, alt, .. } => Some((alt.as_str(), src.as_str())),
            _ => None,
        })
        .collect();
    assert_eq!(images, vec![("local", "docs/flow.svg")]);
    for text in ["root", "query", "fragment", "image"] {
        assert!(children
            .iter()
            .any(|node| matches!(node, Node::Text(value) if value == text)));
    }
}

#[test]
fn external_href_is_preserved_for_attribute_assignment() {
    let raw = "https://example.com/\"><a/onmouseover=alert(1)>";
    let nodes = resolved(&format!("[外部]({raw})"), "docs/audit.md");
    assert_eq!(link_href(&nodes).as_deref(), Some(raw));
}

#[test]
fn resolves_local_links_against_the_document_directory() {
    let nodes = resolved(
        "[next](./next.md) [up](../index.md) [top](../index.md#x)",
        "docs/guide.md",
    );
    let first = link_href(&nodes).expect("link");
    assert_eq!(first, "./?page=docs/next.md");
    assert!(nodes.iter().any(|node| matches!(node, Node::Paragraph(_))));
    assert!(match &nodes[0] {
        Node::Paragraph(children) => children
            .iter()
            .any(|node| matches!(node, Node::Text(text) if text == "top")),
        _ => false,
    });
}

#[test]
fn heading_fragments_stay_fragments() {
    let nodes = resolved("[same](#h-notes)", "docs/guide.md");
    assert_eq!(link_href(&nodes).as_deref(), Some("#h-notes"));

    let nodes = resolved("[next](./next.md#h-notes)", "docs/guide.md");
    assert_eq!(
        link_href(&nodes).as_deref(),
        Some("./?page=docs/next.md#h-notes")
    );

    let nodes = resolved("[up](../index.md#h-top)", "docs/guide.md");
    assert_eq!(link_href(&nodes).as_deref(), Some("./?page=index.md#h-top"));

    let nodes = resolved("[jp](#h-x4ed5-x7d44-x307f)", "index.md");
    assert_eq!(link_href(&nodes).as_deref(), Some("#h-x4ed5-x7d44-x307f"));
    // Japanese names keep working when a heading link names their document.
    let nodes = resolved("[jp](使い方.md#h-notes)", "index.md");
    assert_eq!(
        link_href(&nodes).as_deref(),
        Some("./?page=%E4%BD%BF%E3%81%84%E6%96%B9.md#h-notes")
    );
}

#[test]
fn heading_fragments_are_checked_and_kept_out_of_the_fetch_target() {
    // The generated link separates the page value and the fragment, so the
    // fragment never becomes part of the requested file name.
    let nodes = resolved("[next](./next.md#h-notes)", "docs/guide.md");
    let href = link_href(&nodes).expect("link");
    let (path, fragment) = href.split_once('#').expect("fragment");
    let query = path.strip_prefix("./").expect("shell link");
    assert_eq!(page_from_search(query).unwrap().as_str(), "docs/next.md");
    assert!(is_anchor_id(fragment));

    // Fragments that were not generated are rejected with the rest of the
    // reference, so an arbitrary query or a hand-made anchor stays text.
    for markdown in [
        "[x](#top)",
        "[x](#)",
        "[x](#h-Notes)",
        "[x](#h-)",
        "[x](#日本)",
        "[x](#h-a--b)",
        "[x](#h-a#h-b)",
        "[x](./next.md#top)",
        "[x](./next.md?x=1#h-notes)",
        "[x](./next.md#h-notes?x=1)",
    ] {
        let nodes = resolved(markdown, "docs/guide.md");
        assert!(
            paragraph(&nodes)
                .iter()
                .all(|node| !matches!(node, Node::Link { .. })),
            "unexpected link for {markdown}"
        );
    }
    // Images never take a fragment.
    let nodes = resolved("![fig](./flow.svg#h-notes)", "docs/guide.md");
    assert!(paragraph(&nodes)
        .iter()
        .all(|node| !matches!(node, Node::Image { .. })));
}

#[test]
fn rejects_references_that_escape_the_base() {
    for markdown in [
        "[escape](../../other.md)",
        "[escape](../up.md)",
        "![escape](../../x.png)",
        "[query](./next.md?x)",
        "[fragment](./next.md#x)",
        "[absolute](/index.md)",
        "![absolute](/x.png)",
        "[encoded separator](a%2Fb.md)",
    ] {
        let nodes = resolved(markdown, "index.md");
        let paragraph = paragraph(&nodes);
        assert!(
            paragraph
                .iter()
                .all(|node| !matches!(node, Node::Link { .. } | Node::Image { .. })),
            "unexpected link or image for {markdown}: {paragraph:?}"
        );
    }
}

#[test]
fn resolves_assets_and_external_links() {
    let nodes = resolved(
        "[pdf](./manual.pdf) [site](https://example.com/a?b=1#c) ![fig](../assets/flow.svg)",
        "docs/guide.md",
    );
    let paragraph = paragraph(&nodes);
    let hrefs: Vec<&str> = paragraph
        .iter()
        .filter_map(|node| match node {
            Node::Link { href, .. } => Some(href.as_str()),
            _ => None,
        })
        .collect();
    assert_eq!(
        hrefs,
        vec!["docs/manual.pdf", "https://example.com/a?b=1#c"]
    );
    let images: Vec<&str> = paragraph
        .iter()
        .filter_map(|node| match node {
            Node::Image { src, .. } => Some(src.as_str()),
            _ => None,
        })
        .collect();
    assert_eq!(images, vec!["assets/flow.svg"]);
}

#[test]
fn resolves_percent_encoded_segments_once() {
    let nodes = resolved("[next](./%6e%65xt.md)", "docs/guide.md");
    assert_eq!(link_href(&nodes).as_deref(), Some("./?page=docs/next.md"));
}

#[test]
fn image_alt_text_survives_rejection() {
    let nodes = resolved("![図](../../outside.png)", "docs/guide.md");
    assert_eq!(paragraph(&nodes), &vec![Node::Text("図".into())]);
}

#[test]
fn external_images_are_rejected_before_resolution() {
    let nodes = resolved("![外部](https://example.com/x.png)", "docs/guide.md");
    assert_eq!(paragraph(&nodes), &vec![Node::Text("外部".into())]);
}

#[test]
fn index_document_cannot_link_above_the_base() {
    let nodes = resolved("[up](../x.md)", "index.md");
    assert_eq!(paragraph(&nodes), &vec![Node::Text("up".into())]);

    let nodes = resolved("[down](./docs/guide.md)", "index.md");
    assert_eq!(link_href(&nodes).as_deref(), Some("./?page=docs/guide.md"));
}

#[test]
fn shipped_documents_parse_and_resolve() {
    let documents = [
        ("index.md", include_str!("../../../site/index.md")),
        (
            "docs/overview.md",
            include_str!("../../../site/docs/overview.md"),
        ),
        ("docs/guide.md", include_str!("../../../site/docs/guide.md")),
        ("docs/next.md", include_str!("../../../site/docs/next.md")),
    ];
    for (document, markdown) in documents {
        let current = DocumentPath::parse(document).unwrap();
        let mut nodes =
            parse_markdown(markdown).unwrap_or_else(|error| panic!("{document}: {error}"));
        resolve_links(&mut nodes, &current);
    }
}
