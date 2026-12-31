use ai1stmd_core::{
    page_from_search, parse_markdown, resolve_links, DocumentPath, Node, PageError,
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
        ("日本.md", PageError::NonAscii),
        ("docs/%FF.md", PageError::NonAscii),
        ("docs/%C2%80.md", PageError::NonAscii),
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
