//! Page selection and in-document reference resolution (DESIGN.md 5.1).
//!
//! Phase 2 rules, extended by Phase 4B:
//! - The `page` query parameter selects a document relative to the deployment
//!   base. Values are lowercase `.md`; every segment starts with an ASCII
//!   alphanumeric, hyphen, underscore or Japanese letter, and may continue with
//!   those plus `.`.
//! - Percent escapes are decoded exactly once by the shared segment module.
//!   Encoded separators, a residual `%`, control characters, backslashes and
//!   invalid UTF-8 are rejected. Names are never normalized.
//! - Generated links encode every segment, so `docs/使い方.md` becomes
//!   `./?page=docs/%E4%BD%BF%E3%81%84%E6%96%B9.md`.
//! - Body links and images are resolved against the displayed document. Literal
//!   `.` and `..` are allowed there, but the deployment base cannot be escaped.
//! - Local `.md` links become `./?page=…` shell links. Other local files stay
//!   relative asset links. Query strings on local references are still
//!   rejected; a heading fragment (Phase 4D) is allowed and stays a fragment,
//!   so it never reaches the document request.
//! - `#h-…` links to a heading in the same document keep the fragment only, so
//!   the browser moves inside the page without fetching it again.

use std::fmt;

use crate::segment::{decode_segment, encode_path, validate_segment, SegmentError};
use crate::Node;

/// Document shown when the `page` parameter is absent.
pub const INDEX_DOCUMENT: &str = "index.md";

const PAGE_PARAM: &str = "page";

/// A validated document path relative to the deployment base.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DocumentPath(String);

impl DocumentPath {
    /// Returns the default document, `index.md`.
    pub fn index() -> Self {
        Self(INDEX_DOCUMENT.to_string())
    }

    /// Validates a raw `page` value.
    pub fn parse(raw: &str) -> Result<Self, PageError> {
        if raw.is_empty() {
            return Err(PageError::EmptyValue);
        }
        let mut segments = Vec::new();
        for part in raw.split('/') {
            let segment = decode_segment(part).map_err(page_error)?;
            validate_segment(&segment).map_err(page_error)?;
            segments.push(segment);
        }
        let last = segments.last().expect("at least one segment");
        if !last.ends_with(".md") {
            return Err(PageError::NotMarkdown);
        }
        Ok(Self(segments.join("/")))
    }

    /// Canonical path such as `index.md` or `docs/使い方.md`.
    pub fn as_str(&self) -> &str {
        &self.0
    }

    /// The same path with every segment percent-encoded, for URLs and `href`.
    pub fn to_url(&self) -> String {
        encode_path(&self.0)
    }

    fn parent_segments(&self) -> Vec<String> {
        let mut segments: Vec<String> = self.0.split('/').map(str::to_string).collect();
        segments.pop();
        segments
    }
}

/// Errors produced while parsing the `page` parameter.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PageError {
    /// The value is empty (`?page=` or `?page`).
    EmptyValue,
    /// The parameter appears more than once, including encoded names.
    Duplicate,
    /// An empty path segment, such as a leading slash or `//`.
    EmptySegment,
    /// A literal or encoded `.` or `..` segment.
    DotSegment,
    /// A segment contains a character outside the MVP character set.
    InvalidSegment,
    /// The path does not end with lowercase `.md`.
    NotMarkdown,
    /// A `%` is not followed by two hex digits.
    InvalidPercent,
    /// A percent escape decodes to `/` or `\`.
    EncodedSeparator,
    /// A percent escape decodes to another `%` (double encoding).
    EncodedResidualPercent,
    /// A literal backslash is present.
    Backslash,
    /// A control character is present, literal or decoded.
    ControlCharacter,
    /// The decoded value is not valid UTF-8.
    InvalidUtf8,
}

impl fmt::Display for PageError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let message = match self {
            PageError::EmptyValue => "page の値が空です",
            PageError::Duplicate => "page が複数指定されています",
            PageError::EmptySegment => "ページ指定に空の区間があります",
            PageError::DotSegment => "ページ指定に . または .. の区間は使えません",
            PageError::InvalidSegment => "ページ指定に使えない文字があります",
            PageError::NotMarkdown => "ページ指定は小文字の .md で終わる必要があります",
            PageError::InvalidPercent => "ページ指定に不正なパーセント表記があります",
            PageError::EncodedSeparator => "ページ指定に符号化された区切り文字があります",
            PageError::EncodedResidualPercent => {
                "ページ指定に二重に符号化されたパーセントがあります"
            }
            PageError::Backslash => "ページ指定に逆斜線があります",
            PageError::ControlCharacter => "ページ指定に制御文字があります",
            PageError::InvalidUtf8 => "ページ指定が正しいUTF-8ではありません",
        };
        f.write_str(message)
    }
}

impl std::error::Error for PageError {}

/// Extracts the document path from a location search string.
///
/// An empty or `?` search selects [`INDEX_DOCUMENT`]. Parameter names are
/// decoded before duplicate detection so `%70age` counts as `page`.
pub fn page_from_search(search: &str) -> Result<DocumentPath, PageError> {
    let query = search.strip_prefix('?').unwrap_or(search);
    let mut page_value: Option<&str> = None;

    for pair in query.split('&') {
        if pair.is_empty() {
            continue;
        }
        let (raw_name, value) = match pair.split_once('=') {
            Some((name, value)) => (name, Some(value)),
            None => (pair, None),
        };
        if !matches!(decode_name(raw_name).as_deref(), Some(PAGE_PARAM)) {
            continue;
        }
        if page_value.is_some() {
            return Err(PageError::Duplicate);
        }
        page_value = Some(value.ok_or(PageError::EmptyValue)?);
    }

    match page_value {
        None => Ok(DocumentPath::index()),
        Some(raw) => DocumentPath::parse(raw),
    }
}

/// Rewrites links and images in a parsed tree for the displayed document.
///
/// Local Markdown links become `?page=…` links, other local files become
/// base-relative asset links, and absolute `http`/`https` links are preserved.
/// Invalid links keep only their visible text; invalid images keep only their
/// alternative text.
pub fn resolve_links(nodes: &mut Vec<Node>, current: &DocumentPath) {
    let taken = std::mem::take(nodes);
    *nodes = resolve_list(taken, current);
}

fn resolve_list(nodes: Vec<Node>, current: &DocumentPath) -> Vec<Node> {
    nodes
        .into_iter()
        .flat_map(|node| resolve_node(node, current))
        .collect()
}

fn resolve_node(node: Node, current: &DocumentPath) -> Vec<Node> {
    match node {
        Node::Heading {
            level,
            id,
            children,
        } => vec![Node::Heading {
            level,
            id,
            children: resolve_list(children, current),
        }],
        Node::Paragraph(children) => vec![Node::Paragraph(resolve_list(children, current))],
        Node::BlockQuote(children) => vec![Node::BlockQuote(resolve_list(children, current))],
        Node::List {
            ordered,
            start,
            items,
        } => vec![Node::List {
            ordered,
            start,
            items: items
                .into_iter()
                .map(|item| resolve_list(item, current))
                .collect(),
        }],
        Node::Table {
            alignments,
            head,
            rows,
        } => vec![Node::Table {
            alignments,
            head: head
                .into_iter()
                .map(|row| resolve_row(row, current))
                .collect(),
            rows: rows
                .into_iter()
                .map(|row| resolve_row(row, current))
                .collect(),
        }],
        Node::Emphasis(children) => vec![Node::Emphasis(resolve_list(children, current))],
        Node::Strong(children) => vec![Node::Strong(resolve_list(children, current))],
        Node::Strikethrough(children) => {
            vec![Node::Strikethrough(resolve_list(children, current))]
        }
        Node::Link {
            href,
            title,
            children,
        } => {
            let children = resolve_list(children, current);
            match resolve_link_href(&href, current) {
                Some(href) => vec![Node::Link {
                    href,
                    title,
                    children,
                }],
                None => children,
            }
        }
        // A wikilink already names a deployment-base document and holds its
        // shell URL (Phase 6A); resolving it again against the open article
        // would look for the file in the wrong folder.
        Node::WikiLink { href, children } => vec![Node::WikiLink { href, children }],
        Node::Image { src, alt, title } => match resolve_image_src(&src, current) {
            Some(src) => vec![Node::Image { src, alt, title }],
            None => {
                if alt.trim().is_empty() {
                    Vec::new()
                } else {
                    vec![Node::Text(alt)]
                }
            }
        },
        other => vec![other],
    }
}

fn resolve_row(row: crate::Row, current: &DocumentPath) -> crate::Row {
    row.into_iter()
        .map(|cell| resolve_list(cell, current))
        .collect()
}

fn resolve_link_href(raw: &str, current: &DocumentPath) -> Option<String> {
    if has_http_scheme(raw) {
        return Some(raw.to_string());
    }
    let (target, fragment) = match raw.split_once('#') {
        Some((target, fragment)) => (target, Some(fragment)),
        None => (raw, None),
    };
    // The fragment must be a generated heading id; anything else is dropped.
    let fragment = match fragment {
        Some(value) => {
            if !crate::is_anchor_id(value) {
                return None;
            }
            Some(value)
        }
        None => None,
    };
    if target.is_empty() {
        // Same-document reference: no shell URL and no request, so following it
        // moves inside the rendered page and stays out of the network.
        return fragment.map(|id| format!("#{id}"));
    }
    let path = resolve_relative_path(target, current)?;
    let encoded = if path.ends_with(".md") {
        document_href(&path)
    } else {
        encode_path(&path)
    };
    match fragment {
        // A link that names the open document is still a same-document move:
        // `./index.md#h-x` must not reload the article through the shell URL.
        Some(id) if path == current.as_str() => Some(format!("#{id}")),
        Some(id) => Some(format!("{encoded}#{id}")),
        None => Some(encoded),
    }
}

/// Shell URL for a validated document path.
///
/// Every segment is encoded, so the browser cannot re-encode a name
/// differently from the file that is actually deployed.
pub(crate) fn document_href(path: &str) -> String {
    format!("./?page={}", encode_path(path))
}

fn resolve_image_src(raw: &str, current: &DocumentPath) -> Option<String> {
    if has_http_scheme(raw) {
        return None;
    }
    Some(encode_path(&resolve_relative_path(raw, current)?))
}

fn has_http_scheme(raw: &str) -> bool {
    let Some(colon) = raw.find(':') else {
        return false;
    };
    let scheme = &raw[..colon];
    scheme.eq_ignore_ascii_case("http") || scheme.eq_ignore_ascii_case("https")
}

/// Resolves `raw` against the directory of `current` and keeps it inside the
/// deployment base. Returns the canonical base-relative path.
fn resolve_relative_path(raw: &str, current: &DocumentPath) -> Option<String> {
    if raw.is_empty() || raw.starts_with('/') || raw.contains('?') || raw.contains('#') {
        return None;
    }

    let mut stack = current.parent_segments();
    for part in raw.split('/') {
        match part {
            "." => {}
            ".." => {
                stack.pop()?;
            }
            _ => {
                let segment = decode_segment(part).ok()?;
                validate_segment(&segment).ok()?;
                stack.push(segment);
            }
        }
    }
    if stack.is_empty() {
        return None;
    }
    Some(stack.join("/"))
}

fn page_error(error: SegmentError) -> PageError {
    match error {
        SegmentError::InvalidPercent => PageError::InvalidPercent,
        SegmentError::EncodedSeparator => PageError::EncodedSeparator,
        SegmentError::EncodedResidualPercent => PageError::EncodedResidualPercent,
        SegmentError::Backslash => PageError::Backslash,
        SegmentError::ControlCharacter => PageError::ControlCharacter,
        SegmentError::InvalidUtf8 => PageError::InvalidUtf8,
        SegmentError::Empty => PageError::EmptySegment,
        SegmentError::Dot => PageError::DotSegment,
        SegmentError::InvalidChar => PageError::InvalidSegment,
    }
}

fn decode_name(raw: &str) -> Option<String> {
    let bytes = raw.as_bytes();
    let mut decoded = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%' {
            let high = bytes.get(index + 1).and_then(|byte| hex_value(*byte))?;
            let low = bytes.get(index + 2).and_then(|byte| hex_value(*byte))?;
            decoded.push((high << 4) | low);
            index += 3;
        } else {
            decoded.push(bytes[index]);
            index += 1;
        }
    }
    String::from_utf8(decoded).ok()
}

fn hex_value(byte: u8) -> Option<u8> {
    match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        b'A'..=b'F' => Some(byte - b'A' + 10),
        _ => None,
    }
}

#[test]
fn only_literal_dots_navigate_in_body_urls() {
    let page = DocumentPath::parse("docs/audit.md").unwrap();
    for part in ["%2e", "%2E%2e", ".%2e", "%2e."] {
        let mut nodes = crate::parse_markdown(&format!(
            "[link]({part}/index.md) ![alt]({part}/assets/flow.svg)"
        ))
        .unwrap();
        resolve_links(&mut nodes, &page);
        assert_eq!(
            nodes,
            vec![Node::Paragraph(vec![
                Node::Text("link".into()),
                Node::Text(" ".into()),
                Node::Text("alt".into())
            ])]
        );
        assert_eq!(resolve_link_href(&format!("{part}/index.md"), &page), None);
        assert_eq!(
            resolve_image_src(&format!("{part}/assets/flow.svg"), &page),
            None
        );
    }
    assert_eq!(
        resolve_link_href("../index.md", &page).as_deref(),
        Some("./?page=index.md")
    );
    assert_eq!(
        resolve_image_src("../assets/flow.svg", &page).as_deref(),
        Some("assets/flow.svg")
    );
}
