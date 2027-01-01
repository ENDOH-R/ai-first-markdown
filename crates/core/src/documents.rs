//! Human navigation built from `llms.txt` (DESIGN.md 6.2, Phase 4C).
//!
//! The AI index is the single list of documents: the viewer reads the
//! `## Documents` section, keeps the local Markdown links in the order they are
//! written, and shows them as navigation. The rules are deliberately strict so
//! that a broken or hostile index can only remove entries, never add a target
//! the `page` rules would reject:
//!
//! - Only the `## Documents` section is read; the next level-2 (or level-1)
//!   heading ends it.
//! - A link target must be a relative path that `DocumentPath::parse` accepts,
//!   so external URLs, absolute paths, dot segments, queries, fragments,
//!   non-Markdown files, encoded separators and disallowed characters are
//!   skipped. One leading `./` is allowed because the shipped indexes use it.
//! - The first entry for a path wins; later duplicates are dropped.
//! - The label is the plain text of the link, trimmed and collapsed. Entries
//!   without text are skipped; very long labels are shortened.
//! - At most [`MAX_INDEX_ENTRIES`] entries are kept and the whole file is
//!   limited to [`MAX_INDEX_BYTES`], so the list cannot stall the page.

use crate::page::DocumentPath;
use pulldown_cmark::{Event, Parser, Tag, TagEnd};

/// Heading text that starts the document list (compared case-insensitively).
pub const DOCUMENTS_HEADING: &str = "Documents";

/// Largest `llms.txt` the viewer reads, measured after BOM removal.
pub const MAX_INDEX_BYTES: usize = 64 * 1024;

/// Largest number of navigation entries taken from the index.
pub const MAX_INDEX_ENTRIES: usize = 50;

/// Longest label kept for one entry, in characters.
pub const MAX_INDEX_TITLE_CHARS: usize = 120;

/// One navigable document taken from the index.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DocumentEntry {
    /// Label shown to the reader; plain text, never HTML.
    pub title: String,
    /// Validated path relative to the deployment base.
    pub path: DocumentPath,
}

/// Entries read from the index, plus whether the index held more entries.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DocumentIndex {
    /// The entries the viewer may show, in written order.
    pub entries: Vec<DocumentEntry>,
    /// A further valid, distinct entry was written after the limit.
    pub truncated: bool,
}

/// Errors returned while turning `llms.txt` bytes into entries.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IndexError {
    /// The file is larger than [`MAX_INDEX_BYTES`].
    TooLarge { size: usize },
    /// The file is not valid UTF-8.
    InvalidUtf8,
}

/// Decodes `llms.txt` and returns its document entries.
pub fn document_index(bytes: &[u8]) -> Result<Vec<DocumentEntry>, IndexError> {
    document_index_report(bytes).map(|index| index.entries)
}

/// Decodes `llms.txt` and also reports whether entries were dropped.
///
/// The entry list itself is unchanged; the extra flag lets the reader (Phase
/// 5A search) say that the index holds more documents than are shown.
pub fn document_index_report(bytes: &[u8]) -> Result<DocumentIndex, IndexError> {
    let body = bytes.strip_prefix(crate::BOM).unwrap_or(bytes);
    if body.len() > MAX_INDEX_BYTES {
        return Err(IndexError::TooLarge { size: body.len() });
    }
    let text = std::str::from_utf8(body).map_err(|_| IndexError::InvalidUtf8)?;
    Ok(parse_document_index_report(text))
}

/// Returns the entries of the `## Documents` section in written order.
///
/// Invalid entries are skipped instead of failing the whole list, so one
/// mistyped line never hides the other documents.
pub fn parse_document_index(markdown: &str) -> Vec<DocumentEntry> {
    parse_document_index_report(markdown).entries
}

/// The entries of the `## Documents` section, and whether it was longer.
///
/// `truncated` is true when a further valid, distinct entry follows the
/// [`MAX_INDEX_ENTRIES`] kept ones, whether it is the 51st line or the 51st
/// valid link after invalid or duplicate lines. The list stops at the limit
/// exactly as before; only the flag is new.
pub fn parse_document_index_report(markdown: &str) -> DocumentIndex {
    let mut entries: Vec<DocumentEntry> = Vec::new();
    let mut seen: Vec<String> = Vec::new();
    let mut in_documents = false;
    let mut heading: Option<(u8, String)> = None;
    let mut link: Option<String> = None;
    let mut label = String::new();

    for event in Parser::new(markdown) {
        match event {
            Event::Start(Tag::Heading { level, .. }) => {
                heading = Some((level as u8, String::new()));
            }
            Event::End(TagEnd::Heading(_)) => {
                if let Some((level, text)) = heading.take() {
                    if level <= 2 {
                        in_documents =
                            level == 2 && text.trim().eq_ignore_ascii_case(DOCUMENTS_HEADING);
                    }
                }
            }
            Event::Start(Tag::Link { dest_url, .. }) if in_documents => {
                if link.is_none() {
                    link = Some(dest_url.to_string());
                    label.clear();
                }
            }
            Event::End(TagEnd::Link) => {
                if let Some(href) = link.take() {
                    push_entry(&mut entries, &mut seen, &href, &label);
                    // One entry past the limit is enough to know it was cut.
                    if entries.len() > MAX_INDEX_ENTRIES {
                        break;
                    }
                }
            }
            Event::Text(text) | Event::Code(text) => {
                if let Some((_, heading_text)) = heading.as_mut() {
                    heading_text.push_str(&text);
                } else if link.is_some() {
                    label.push_str(&text);
                }
            }
            Event::SoftBreak | Event::HardBreak if link.is_some() => label.push(' '),
            _ => {}
        }
    }

    let truncated = entries.len() > MAX_INDEX_ENTRIES;
    entries.truncate(MAX_INDEX_ENTRIES);
    DocumentIndex { entries, truncated }
}

fn push_entry(entries: &mut Vec<DocumentEntry>, seen: &mut Vec<String>, href: &str, label: &str) {
    let Some(path) = document_path(href) else {
        return;
    };
    if seen.iter().any(|known| known == path.as_str()) {
        return;
    }
    let title = shorten(&label.split_whitespace().collect::<Vec<_>>().join(" "));
    if title.is_empty() {
        return;
    }
    seen.push(path.as_str().to_string());
    entries.push(DocumentEntry { title, path });
}

/// Validates one index target, allowing a single leading `./`.
fn document_path(raw: &str) -> Option<DocumentPath> {
    let value = raw.strip_prefix("./").unwrap_or(raw);
    DocumentPath::parse(value).ok()
}

fn shorten(label: &str) -> String {
    if label.chars().count() <= MAX_INDEX_TITLE_CHARS {
        return label.to_string();
    }
    let mut short: String = label.chars().take(MAX_INDEX_TITLE_CHARS).collect();
    short.push('…');
    short
}

#[cfg(test)]
mod tests {
    use super::*;

    fn titles(entries: &[DocumentEntry]) -> Vec<String> {
        entries.iter().map(|entry| entry.title.clone()).collect()
    }

    fn paths(entries: &[DocumentEntry]) -> Vec<String> {
        entries
            .iter()
            .map(|entry| entry.path.as_str().to_string())
            .collect()
    }

    #[test]
    fn reads_only_the_documents_section() {
        let markdown = "# Site\n\n- [Top](./index.md)\n\n## Documents\n\n- [Home](./index.md)\n- [Guide](docs/guide.md)\n\n## Notes\n\n- [Note](./docs/note.md)\n";
        let entries = parse_document_index(markdown);
        assert_eq!(titles(&entries), vec!["Home", "Guide"]);
        assert_eq!(paths(&entries), vec!["index.md", "docs/guide.md"]);
    }

    #[test]
    fn heading_match_ignores_case_and_surrounding_space() {
        let markdown = "##  Documents  \n\n- [Home](index.md)\n";
        assert_eq!(paths(&parse_document_index(markdown)), vec!["index.md"]);
        let markdown = "# Documents\n\n- [Home](index.md)\n";
        assert!(parse_document_index(markdown).is_empty());
    }

    #[test]
    fn keeps_the_first_entry_for_a_path() {
        let markdown =
            "## Documents\n\n- [Home](index.md)\n- [Start](./index.md)\n- [Guide](docs/guide.md)\n";
        let entries = parse_document_index(markdown);
        assert_eq!(titles(&entries), vec!["Home", "Guide"]);
    }

    #[test]
    fn skips_targets_the_page_rule_rejects() {
        let markdown = concat!(
            "## Documents\n\n",
            "- [External](https://example.com/a.md)\n",
            "- [Schemeless](//example.com/a.md)\n",
            "- [Absolute](/index.md)\n",
            "- [Above](../index.md)\n",
            "- [Inner](docs/../index.md)\n",
            "- [Query](index.md?view=raw)\n",
            "- [Fragment](index.md#top)\n",
            "- [Style](style.css)\n",
            "- [Upper](docs/guide.MD)\n",
            "- [Space](docs/a b.md)\n",
            "- [Separator](docs%2Fguide.md)\n",
            "- [Backslash](docs\\guide.md)\n",
            "- [Remote](mailto:owner@example.com)\n",
            "- [Script](javascript:alert(1))\n",
            "- [Empty]()\n",
            "- [Home](index.md)\n",
        );
        assert_eq!(paths(&parse_document_index(markdown)), vec!["index.md"]);
    }

    #[test]
    fn keeps_japanese_targets_and_labels() {
        let markdown = "## Documents\n\n- [使い方](./docs/使い方.md)\n- [ガイド](docs/ガイド/概要.md)\n- [壊れた](docs/か\u{3099}.md)\n";
        let entries = parse_document_index(markdown);
        assert_eq!(titles(&entries), vec!["使い方", "ガイド"]);
        assert_eq!(
            entries[0].path.to_url(),
            "docs/%E4%BD%BF%E3%81%84%E6%96%B9.md"
        );
    }

    #[test]
    fn labels_are_plain_text_and_shortened() {
        let markdown = "## Documents\n\n- [**Home** `code`](./index.md)\n- [](docs/guide.md)\n- [Next\n  page](docs/next.md)\n";
        let entries = parse_document_index(markdown);
        assert_eq!(titles(&entries), vec!["Home code", "Next page"]);

        let long = "x".repeat(MAX_INDEX_TITLE_CHARS + 10);
        let markdown = format!("## Documents\n\n- [{long}](index.md)\n");
        let entries = parse_document_index(&markdown);
        assert_eq!(entries[0].title.chars().count(), MAX_INDEX_TITLE_CHARS + 1);
        assert!(entries[0].title.ends_with('…'));
    }

    #[test]
    fn stops_after_the_entry_limit() {
        let mut markdown = String::from("## Documents\n\n");
        for index in 0..(MAX_INDEX_ENTRIES + 5) {
            markdown.push_str(&format!("- [Doc {index}](docs/doc{index}.md)\n"));
        }
        let entries = parse_document_index(&markdown);
        assert_eq!(entries.len(), MAX_INDEX_ENTRIES);
        assert_eq!(entries[0].title, "Doc 0");
        assert_eq!(
            entries[MAX_INDEX_ENTRIES - 1].title,
            format!("Doc {}", MAX_INDEX_ENTRIES - 1)
        );
    }

    #[test]
    fn one_entry_past_the_limit_is_reported_without_changing_the_list() {
        let mut markdown = String::from("## Documents\n\n");
        for index in 0..MAX_INDEX_ENTRIES + 1 {
            markdown.push_str(&format!("- [Doc {index}](docs/doc{index}.md)\n"));
        }
        let report = parse_document_index_report(&markdown);
        assert!(report.truncated);
        assert_eq!(report.entries.len(), MAX_INDEX_ENTRIES);
        // The older API keeps returning exactly the same entries.
        let entries = parse_document_index(&markdown);
        assert_eq!(entries, report.entries);
        assert_eq!(
            entries[MAX_INDEX_ENTRIES - 1].title,
            format!("Doc {}", MAX_INDEX_ENTRIES - 1)
        );

        // Exactly at the limit is not truncation.
        markdown.truncate(markdown.rfind("- [").unwrap());
        let report = parse_document_index_report(&markdown);
        assert!(!report.truncated);
        assert_eq!(report.entries.len(), MAX_INDEX_ENTRIES);
    }

    #[test]
    fn the_entry_past_the_limit_must_be_valid_and_new() {
        let mut markdown = String::from("## Documents\n\n");
        for index in 0..MAX_INDEX_ENTRIES {
            markdown.push_str(&format!("- [Doc {index}](docs/doc{index}.md)\n"));
        }
        for extra in [
            "- [Duplicate](docs/doc0.md)\n",
            "- [External](https://example.com/a.md)\n",
            "- [Style](style.css)\n",
            "- [](docs/empty.md)\n",
        ] {
            let report = parse_document_index_report(&(markdown.clone() + extra));
            assert!(!report.truncated, "{extra}");
            assert_eq!(report.entries.len(), MAX_INDEX_ENTRIES);
        }
        let report = parse_document_index_report(&(markdown + "- [Extra](docs/extra.md)\n"));
        assert!(report.truncated);
        assert_eq!(report.entries.len(), MAX_INDEX_ENTRIES);
        assert!(report
            .entries
            .iter()
            .all(|entry| entry.path.as_str() != "docs/extra.md"));
    }

    #[test]
    fn byte_decoding_reports_truncation_too() {
        let mut markdown = String::from("## Documents\n\n");
        for index in 0..MAX_INDEX_ENTRIES + 1 {
            markdown.push_str(&format!("- [Doc {index}](docs/doc{index}.md)\n"));
        }
        let report = document_index_report(markdown.as_bytes()).unwrap();
        assert!(report.truncated);
        assert_eq!(report.entries.len(), MAX_INDEX_ENTRIES);
        assert_eq!(document_index(markdown.as_bytes()).unwrap(), report.entries);
        assert_eq!(document_index_report(&[0xff]), Err(IndexError::InvalidUtf8));
    }

    #[test]
    fn missing_section_or_links_yield_no_entries() {
        assert!(parse_document_index("").is_empty());
        assert!(parse_document_index("# Site\n\n## Documents\n").is_empty());
        assert!(parse_document_index("## Notes\n\n- [Home](index.md)\n").is_empty());
    }

    #[test]
    fn index_bytes_are_limited_and_must_be_utf8() {
        let mut body = String::from("## Documents\n\n- [Home](index.md)\n");
        assert_eq!(
            document_index(body.as_bytes()).unwrap()[0].path.as_str(),
            "index.md"
        );
        assert_eq!(
            document_index(&[0xef, 0xbb, 0xbf, b'#', b' ', b'A', b'\n']).unwrap(),
            Vec::new()
        );
        assert_eq!(document_index(&[0xff]), Err(IndexError::InvalidUtf8));

        body.push_str(&"x".repeat(MAX_INDEX_BYTES));
        assert!(matches!(
            document_index(body.as_bytes()),
            Err(IndexError::TooLarge { .. })
        ));
    }
}
