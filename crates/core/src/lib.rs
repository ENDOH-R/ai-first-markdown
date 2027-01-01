//! AI1stMD core: UTF-8 decoding, Markdown parsing and URL policy.
//!
//! The crate has no browser dependencies. It runs natively for tests and is
//! reused by the WASM viewer. Parsing produces a tree of allowed elements only;
//! raw HTML is kept as text so that the viewer never inserts unverified HTML.
//! The `llms.txt` navigation index is parsed here too, so the browser only
//! binds it to the DOM.

mod anchors;
mod documents;
mod page;
mod search;
mod segment;
mod url;
mod wikilink;

pub use anchors::{
    anchor_slug, is_anchor_id, table_of_contents, HeadingAnchors, TocEntry, ANCHOR_PREFIX,
    EMPTY_HEADING_ANCHOR, MAX_ANCHOR_CHARS, MAX_ANCHOR_SLUG_CHARS, MAX_TOC_LABEL_CHARS,
    TOC_FIRST_LEVEL, TOC_LAST_LEVEL,
};
pub use documents::{
    document_index, document_index_report, parse_document_index, parse_document_index_report,
    DocumentEntry, DocumentIndex, IndexError, DOCUMENTS_HEADING, MAX_INDEX_BYTES,
    MAX_INDEX_ENTRIES, MAX_INDEX_TITLE_CHARS,
};
pub use page::{page_from_search, resolve_links, DocumentPath, PageError, INDEX_DOCUMENT};
pub use search::{
    find_folded, fold_ascii, match_document, match_folded, query_needle, snippet_at, DocumentMatch,
    Snippet, MAX_SEARCH_BYTES, MAX_SEARCH_DOCUMENTS, MAX_SNIPPET_CHARS, SNIPPET_LEAD_CHARS,
};
pub use url::{sanitize_url, UrlContext};

use pulldown_cmark::{
    Alignment as CmAlignment, CodeBlockKind, Event, LinkType, Options, Parser, Tag, TagEnd,
};
use std::fmt;

/// Maximum accepted document size in bytes, measured after BOM removal.
pub const MAX_DOCUMENT_BYTES: usize = 1024 * 1024;

/// Maximum decoded response size: the document limit plus a possible UTF-8 BOM.
///
/// Fetch code uses this to abort oversized responses before buffering them.
pub const MAX_WIRE_BYTES: usize = MAX_DOCUMENT_BYTES + 3;

/// Maximum nesting depth of Markdown elements, including inline elements.
pub const MAX_NESTING_DEPTH: usize = 64;

pub(crate) const BOM: &[u8] = b"\xEF\xBB\xBF";

/// Errors returned while turning bytes into text.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DecodeError {
    /// The document is larger than [`MAX_DOCUMENT_BYTES`].
    TooLarge { size: usize },
    /// The bytes are not valid UTF-8.
    InvalidUtf8,
}

impl fmt::Display for DecodeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            DecodeError::TooLarge { size } => write!(
                f,
                "文書が大きすぎます（{size} バイト、上限 {MAX_DOCUMENT_BYTES} バイト）"
            ),
            DecodeError::InvalidUtf8 => f.write_str("文書が UTF-8 として不正です"),
        }
    }
}

impl std::error::Error for DecodeError {}

/// Decodes Markdown bytes as UTF-8 and removes a single leading BOM.
pub fn decode_markdown(bytes: &[u8]) -> Result<String, DecodeError> {
    let body = bytes.strip_prefix(BOM).unwrap_or(bytes);
    if body.len() > MAX_DOCUMENT_BYTES {
        return Err(DecodeError::TooLarge { size: body.len() });
    }
    String::from_utf8(body.to_vec()).map_err(|_| DecodeError::InvalidUtf8)
}

/// Errors returned while parsing Markdown.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ParseError {
    /// Nesting exceeded [`MAX_NESTING_DEPTH`].
    TooDeep { limit: usize },
}

impl fmt::Display for ParseError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ParseError::TooDeep { limit } => {
                write!(f, "文書のネストが深すぎます（上限 {limit} 段）")
            }
        }
    }
}

impl std::error::Error for ParseError {}

/// Table column alignment.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Alignment {
    None,
    Left,
    Center,
    Right,
}

pub type Cell = Vec<Node>;
pub type Row = Vec<Cell>;

/// A node in the rendered document tree.
///
/// Only elements the viewer knows how to build are represented. Raw HTML is
/// represented as [`Node::Text`] so it is displayed literally.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Node {
    Heading {
        level: u8,
        /// Fragment-safe id shared by the heading, its link and the contents.
        id: String,
        children: Vec<Node>,
    },
    Paragraph(Vec<Node>),
    BlockQuote(Vec<Node>),
    List {
        ordered: bool,
        start: u64,
        items: Vec<Vec<Node>>,
    },
    CodeBlock {
        lang: Option<String>,
        text: String,
    },
    Table {
        alignments: Vec<Alignment>,
        head: Vec<Row>,
        rows: Vec<Row>,
    },
    Rule,
    TaskMarker(bool),
    Text(String),
    Code(String),
    Emphasis(Vec<Node>),
    Strong(Vec<Node>),
    Strikethrough(Vec<Node>),
    Link {
        href: String,
        title: Option<String>,
        children: Vec<Node>,
    },
    Image {
        src: String,
        alt: String,
        title: Option<String>,
    },
    /// A `[[…]]` reference to another document (Phase 6A).
    ///
    /// `href` already is the shell URL (`./?page=docs/guide.md`): a wikilink
    /// names a document below the deployment base, so it does not depend on
    /// the folder of the article that holds it. The text is plain, so no
    /// element can be nested inside the link.
    WikiLink {
        href: String,
        children: Vec<Node>,
    },
    SoftBreak,
    HardBreak,
}

/// Markdown extensions a page can opt into.
///
/// Every flag is off by default, so [`parse_markdown`] keeps the interpretation
/// of the published documents unchanged.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct ParseOptions {
    /// Turns `[[docs/guide.md]]` into a link to that document (Phase 6A).
    ///
    /// Only the `data-wikilinks="true"` shell attribute enables this; the
    /// written text stays text for every reference the rules refuse.
    pub wikilinks: bool,
}

/// Parses CommonMark + GFM tables, task lists and strikethrough into [`Node`]s.
///
/// Fails with [`ParseError::TooDeep`] when nesting exceeds
/// [`MAX_NESTING_DEPTH`] before the tree is built.
pub fn parse_markdown(markdown: &str) -> Result<Vec<Node>, ParseError> {
    parse_markdown_with(markdown, ParseOptions::default())
}

/// Parses Markdown with the extensions the page chose to enable.
///
/// [`ParseOptions::default`] parses exactly like [`parse_markdown`].
pub fn parse_markdown_with(markdown: &str, options: ParseOptions) -> Result<Vec<Node>, ParseError> {
    let mut cmark = Options::empty();
    cmark.insert(Options::ENABLE_TABLES);
    cmark.insert(Options::ENABLE_TASKLISTS);
    cmark.insert(Options::ENABLE_STRIKETHROUGH);
    if options.wikilinks {
        cmark.insert(Options::ENABLE_WIKILINKS);
    }

    let mut root: Vec<Node> = Vec::new();
    let mut stack: Vec<Frame> = Vec::new();
    let mut depth = 0usize;
    let mut anchors = anchors::HeadingAnchors::new();

    // Offsets are needed only to keep a refused `[[…]]` exactly as written;
    // the slice for a start tag is bounded by the parser, and `get` keeps a
    // future change from turning an unexpected range into a panic.
    for (event, range) in Parser::new_ext(markdown, cmark).into_offset_iter() {
        match event {
            Event::Start(tag) => {
                depth += 1;
                if depth > MAX_NESTING_DEPTH {
                    return Err(ParseError::TooDeep {
                        limit: MAX_NESTING_DEPTH,
                    });
                }
                start_tag(tag, markdown.get(range).unwrap_or(""), &mut stack);
            }
            Event::End(tag) => {
                depth = depth.saturating_sub(1);
                end_tag(tag, &mut root, &mut stack, &mut anchors);
            }
            Event::Text(text) => match stack.last_mut() {
                Some(Frame::Elem {
                    kind: ElemKind::CodeBlock { text: buffer, .. },
                    ..
                }) => buffer.push_str(&text),
                _ => push_node(&mut root, &mut stack, Node::Text(text.into_string())),
            },
            Event::Code(text) => push_node(&mut root, &mut stack, Node::Code(text.into_string())),
            // Raw HTML is content, not markup: keep it as literal text.
            Event::Html(text) | Event::InlineHtml(text) => {
                push_node(&mut root, &mut stack, Node::Text(text.into_string()))
            }
            Event::SoftBreak => push_node(&mut root, &mut stack, Node::SoftBreak),
            Event::HardBreak => push_node(&mut root, &mut stack, Node::HardBreak),
            Event::Rule => push_node(&mut root, &mut stack, Node::Rule),
            Event::TaskListMarker(checked) => {
                push_node(&mut root, &mut stack, Node::TaskMarker(checked))
            }
            _ => {}
        }
    }

    Ok(root)
}

enum ElemKind {
    Heading(u8),
    Paragraph,
    BlockQuote,
    Emphasis,
    Strong,
    Strikethrough,
    CodeBlock {
        lang: Option<String>,
        text: String,
    },
    Link {
        href: String,
        title: Option<String>,
    },
    Image {
        src: String,
        title: Option<String>,
    },
    /// An accepted `[[…]]`. `source` is kept so an alias that only carries
    /// markup still falls back to the written reference.
    WikiLink {
        href: String,
        source: String,
    },
    /// A `[[…]]` kept as the text the author wrote, children dropped.
    WikiLiteral(String),
    /// Children are spliced into the parent (invalid link or image).
    Splice,
}

enum Frame {
    Elem {
        kind: ElemKind,
        children: Vec<Node>,
    },
    Item {
        children: Vec<Node>,
    },
    List {
        ordered: bool,
        start: u64,
        items: Vec<Vec<Node>>,
    },
    Table {
        alignments: Vec<Alignment>,
        head: Vec<Row>,
        rows: Vec<Row>,
        in_head: bool,
    },
    Row {
        cells: Vec<Cell>,
    },
    Cell {
        children: Vec<Node>,
    },
}

fn push_elem(stack: &mut Vec<Frame>, kind: ElemKind) {
    stack.push(Frame::Elem {
        kind,
        children: Vec::new(),
    });
}

fn push_node(root: &mut Vec<Node>, stack: &mut [Frame], node: Node) {
    match stack.last_mut() {
        None => root.push(node),
        Some(Frame::Elem { children, .. }) => children.push(node),
        Some(Frame::Item { children }) => children.push(node),
        Some(Frame::Cell { children }) => children.push(node),
        Some(Frame::List { items, .. }) => {
            if let Some(item) = items.last_mut() {
                item.push(node);
            }
        }
        Some(Frame::Row { .. }) | Some(Frame::Table { .. }) => {}
    }
}

/// Starts an element. `source` is the document slice the parser matched, used
/// only to recognise `[[…]]` references and to keep them verbatim.
fn start_tag(tag: Tag<'_>, source: &str, stack: &mut Vec<Frame>) {
    match tag {
        Tag::Paragraph => push_elem(stack, ElemKind::Paragraph),
        Tag::Heading { level, .. } => push_elem(stack, ElemKind::Heading(level as u8)),
        Tag::BlockQuote(_) => push_elem(stack, ElemKind::BlockQuote),
        Tag::CodeBlock(kind) => push_elem(
            stack,
            ElemKind::CodeBlock {
                lang: code_language(kind),
                text: String::new(),
            },
        ),
        Tag::List(start) => stack.push(Frame::List {
            ordered: start.is_some(),
            start: start.unwrap_or(1),
            items: Vec::new(),
        }),
        Tag::Item => stack.push(Frame::Item {
            children: Vec::new(),
        }),
        Tag::Table(alignments) => stack.push(Frame::Table {
            alignments: alignments.into_iter().map(map_alignment).collect(),
            head: Vec::new(),
            rows: Vec::new(),
            in_head: false,
        }),
        Tag::TableHead => {
            if let Some(Frame::Table { in_head, .. }) = stack.last_mut() {
                *in_head = true;
            }
            stack.push(Frame::Row { cells: Vec::new() });
        }
        Tag::TableRow => stack.push(Frame::Row { cells: Vec::new() }),
        Tag::TableCell => stack.push(Frame::Cell {
            children: Vec::new(),
        }),
        Tag::Emphasis => push_elem(stack, ElemKind::Emphasis),
        Tag::Strong => push_elem(stack, ElemKind::Strong),
        Tag::Strikethrough => push_elem(stack, ElemKind::Strikethrough),
        Tag::Link {
            link_type,
            dest_url,
            title,
            ..
        } => match link_type {
            // A wikilink target is a document below the deployment base, not a
            // URL, so it is checked by its own rules instead of `sanitize_url`.
            LinkType::WikiLink { .. } => match wikilink::href(source) {
                Some(href) => push_elem(
                    stack,
                    ElemKind::WikiLink {
                        href,
                        source: source.to_string(),
                    },
                ),
                None => push_elem(stack, ElemKind::WikiLiteral(source.to_string())),
            },
            _ => match sanitize_url(&dest_url, UrlContext::Link) {
                Some(href) => push_elem(
                    stack,
                    ElemKind::Link {
                        href,
                        title: non_empty(title.into_string()),
                    },
                ),
                None => push_elem(stack, ElemKind::Splice),
            },
        },
        Tag::Image {
            link_type,
            dest_url,
            title,
            ..
        } => match link_type {
            // `![[…]]` is an embed, which the viewer does not offer: the
            // reference stays exactly as written, without an image element.
            LinkType::WikiLink { .. } => {
                push_elem(stack, ElemKind::WikiLiteral(source.to_string()))
            }
            _ => match sanitize_url(&dest_url, UrlContext::Image) {
                Some(src) => push_elem(
                    stack,
                    ElemKind::Image {
                        src,
                        title: non_empty(title.into_string()),
                    },
                ),
                None => push_elem(stack, ElemKind::Splice),
            },
        },
        _ => {}
    }
}

fn end_tag(
    tag: TagEnd,
    root: &mut Vec<Node>,
    stack: &mut Vec<Frame>,
    anchors: &mut anchors::HeadingAnchors,
) {
    match tag {
        TagEnd::Paragraph => close_element(root, stack, |_, children| Node::Paragraph(children)),
        TagEnd::Heading(_) => close_element(root, stack, |kind, children| match kind {
            ElemKind::Heading(level) => {
                let id = anchors.assign(&plain_text(&children));
                Node::Heading {
                    level,
                    id,
                    children,
                }
            }
            _ => Node::Paragraph(children),
        }),
        TagEnd::BlockQuote(_) => {
            close_element(root, stack, |_, children| Node::BlockQuote(children))
        }
        TagEnd::CodeBlock => close_element(root, stack, |kind, children| match kind {
            ElemKind::CodeBlock { lang, text } => Node::CodeBlock { lang, text },
            _ => Node::Paragraph(children),
        }),
        TagEnd::Emphasis => close_element(root, stack, |_, children| Node::Emphasis(children)),
        TagEnd::Strong => close_element(root, stack, |_, children| Node::Strong(children)),
        TagEnd::Strikethrough => {
            close_element(root, stack, |_, children| Node::Strikethrough(children))
        }
        TagEnd::Link => close_element(root, stack, |kind, children| match kind {
            ElemKind::Link { href, title } => Node::Link {
                href,
                title,
                children,
            },
            ElemKind::WikiLink { href, source } => wikilink_node(href, source, children),
            ElemKind::WikiLiteral(source) => Node::Text(source),
            _ => Node::Paragraph(children),
        }),
        TagEnd::Image => close_image(root, stack),
        TagEnd::List(_) => close_list(root, stack),
        TagEnd::Item => close_item(stack),
        TagEnd::TableHead => {
            // pulldown-cmark does not emit a TableRow tag for the header row.
            close_row(stack);
            if let Some(Frame::Table { in_head, .. }) = stack.last_mut() {
                *in_head = false;
            }
        }
        TagEnd::TableRow => close_row(stack),
        TagEnd::TableCell => close_cell(stack),
        TagEnd::Table => {
            if let Some(Frame::Table {
                alignments,
                head,
                rows,
                ..
            }) = stack.pop()
            {
                push_node(
                    root,
                    stack,
                    Node::Table {
                        alignments,
                        head,
                        rows,
                    },
                );
            }
        }
        _ => {}
    }
}

fn close_element<F>(root: &mut Vec<Node>, stack: &mut Vec<Frame>, build: F)
where
    F: FnOnce(ElemKind, Vec<Node>) -> Node,
{
    if let Some(Frame::Elem { kind, children }) = stack.pop() {
        if matches!(kind, ElemKind::Splice) {
            // Invalid link or image: keep the visible text, drop the element.
            for child in children {
                push_node(root, stack, child);
            }
        } else {
            let node = build(kind, children);
            push_node(root, stack, node);
        }
    }
}

/// Builds an accepted wikilink.
///
/// The label is plain text, so the link can never contain a nested link,
/// image or emphasis; without an alias the label is the path as written. An
/// alias that carries no visible text falls back to the whole reference.
fn wikilink_node(href: String, source: String, children: Vec<Node>) -> Node {
    let label = plain_text(&children);
    if label.trim().is_empty() {
        return Node::Text(source);
    }
    Node::WikiLink {
        href,
        children: vec![Node::Text(label)],
    }
}

fn close_image(root: &mut Vec<Node>, stack: &mut Vec<Frame>) {
    if let Some(Frame::Elem { kind, children }) = stack.pop() {
        match kind {
            ElemKind::Image { src, title } => {
                let alt = plain_text(&children);
                push_node(root, stack, Node::Image { src, alt, title });
            }
            // An embed is not offered, so its reference stays the written
            // characters instead of becoming an element or alternative text.
            ElemKind::WikiLiteral(source) => push_node(root, stack, Node::Text(source)),
            _ => {
                // Rejected image: keep only plain alternative text. Nested
                // images and formatting must not survive as renderable nodes.
                let alt = plain_text(&children);
                if !alt.trim().is_empty() {
                    push_node(root, stack, Node::Text(alt));
                }
            }
        }
    }
}

fn close_list(root: &mut Vec<Node>, stack: &mut Vec<Frame>) {
    if let Some(Frame::List {
        ordered,
        start,
        items,
    }) = stack.pop()
    {
        push_node(
            root,
            stack,
            Node::List {
                ordered,
                start,
                items,
            },
        );
    }
}

fn close_item(stack: &mut Vec<Frame>) {
    if let Some(Frame::Item { mut children }) = stack.pop() {
        // Keep task markers inside the following paragraph so the checkbox and
        // its text stay on the same line.
        if matches!(children.first(), Some(Node::TaskMarker(_)))
            && matches!(children.get(1), Some(Node::Paragraph(_)))
        {
            let marker = children.remove(0);
            if let Some(Node::Paragraph(paragraph)) = children.first_mut() {
                paragraph.insert(0, marker);
            }
        }
        if let Some(Frame::List { items, .. }) = stack.last_mut() {
            items.push(children);
        }
    }
}

fn close_row(stack: &mut Vec<Frame>) {
    if let Some(Frame::Row { cells }) = stack.pop() {
        if let Some(Frame::Table {
            head,
            rows,
            in_head,
            ..
        }) = stack.last_mut()
        {
            if *in_head {
                head.push(cells);
            } else {
                rows.push(cells);
            }
        }
    }
}

fn close_cell(stack: &mut Vec<Frame>) {
    if let Some(Frame::Cell { children }) = stack.pop() {
        if let Some(Frame::Row { cells }) = stack.last_mut() {
            cells.push(children);
        }
    }
}

fn map_alignment(alignment: CmAlignment) -> Alignment {
    match alignment {
        CmAlignment::None => Alignment::None,
        CmAlignment::Left => Alignment::Left,
        CmAlignment::Center => Alignment::Center,
        CmAlignment::Right => Alignment::Right,
    }
}

fn code_language(kind: CodeBlockKind<'_>) -> Option<String> {
    match kind {
        CodeBlockKind::Fenced(info) => info.split_whitespace().next().and_then(|token| {
            let valid = token
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '+'));
            (valid && !token.is_empty()).then(|| token.to_string())
        }),
        CodeBlockKind::Indented => None,
    }
}

fn non_empty(value: String) -> Option<String> {
    if value.trim().is_empty() {
        None
    } else {
        Some(value)
    }
}

/// Best-effort plain text used for image alternative text and heading ids.
pub(crate) fn plain_text(nodes: &[Node]) -> String {
    let mut out = String::new();
    append_plain(nodes, &mut out);
    out
}

fn append_plain(nodes: &[Node], out: &mut String) {
    for node in nodes {
        match node {
            Node::Text(text) | Node::Code(text) => out.push_str(text),
            Node::SoftBreak | Node::HardBreak => out.push(' '),
            Node::Heading { children, .. }
            | Node::Paragraph(children)
            | Node::BlockQuote(children)
            | Node::Emphasis(children)
            | Node::Strong(children)
            | Node::Strikethrough(children)
            | Node::Link { children, .. }
            | Node::WikiLink { children, .. } => append_plain(children, out),
            Node::Image { alt, .. } => out.push_str(alt),
            Node::List { items, .. } => {
                for item in items {
                    append_plain(item, out);
                }
            }
            Node::CodeBlock { text, .. } => out.push_str(text),
            Node::Table { head, rows, .. } => {
                for row in head.iter().chain(rows.iter()) {
                    for cell in row {
                        append_plain(cell, out);
                    }
                }
            }
            Node::Rule | Node::TaskMarker(_) => {}
        }
    }
}
