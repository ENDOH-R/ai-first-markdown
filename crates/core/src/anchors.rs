//! Deterministic heading anchors and the in-page table of contents (Phase 4D).
//!
//! The fragment in a shared link must name one heading without depending on
//! how a browser re-encodes or normalizes Unicode, and without asking the
//! viewer to decode it again. Every id is therefore ASCII only:
//!
//! - A dedicated `h-` prefix separates generated ids from any future anchor.
//! - ASCII letters and digits are kept in lower case; a run of them is one
//!   segment, so `Phase 4D` becomes `h-phase-4d`.
//! - Every other letter or digit (kana, Han, other scripts, full-width digits)
//!   is spelled out as its code point, `x` plus lower-case hex, so Japanese
//!   headings stay distinct while the fragment needs no percent-encoding.
//! - Punctuation, symbols, spaces and combining marks separate segments. They
//!   are never normalized away, matching the "names are never normalized" rule
//!   for file names.
//! - A heading with no usable letter gets the fallback [`EMPTY_HEADING_ANCHOR`].
//! - A repeated label gets `-2`, `-3`, … in document order, checking every id
//!   already handed out so a generated suffix cannot collide with a later slug.
//!   The handed-out ids live in a set, so a hostile document at the 1 MiB fetch
//!   limit stays linear instead of comparing every heading with every other.
//! - Ids are capped at [`MAX_ANCHOR_CHARS`] characters, cut at a segment
//!   boundary, so a very long heading cannot produce an unusable fragment.
//!
//! The same ids drive the heading elements, the per-heading links and the
//! table of contents, so a link is identical wherever it is shown.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;

use crate::Node;

/// Prefix of every generated heading id.
pub const ANCHOR_PREFIX: &str = "h-";

/// Id used for a heading whose text has no letter or digit.
pub const EMPTY_HEADING_ANCHOR: &str = "h-section";

/// Longest slug, including the prefix but excluding a duplicate suffix.
pub const MAX_ANCHOR_SLUG_CHARS: usize = 128;

/// Longest id accepted as a fragment, including any duplicate suffix.
pub const MAX_ANCHOR_CHARS: usize = MAX_ANCHOR_SLUG_CHARS + 8;

/// Longest heading label shown in the table of contents, in characters.
pub const MAX_TOC_LABEL_CHARS: usize = 120;

/// Smallest heading level listed in the table of contents.
pub const TOC_FIRST_LEVEL: u8 = 2;

/// Largest heading level listed in the table of contents.
pub const TOC_LAST_LEVEL: u8 = 3;

/// One heading listed in the table of contents.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TocEntry {
    /// Heading level, between [`TOC_FIRST_LEVEL`] and [`TOC_LAST_LEVEL`].
    pub level: u8,
    /// Generated id, shared with the heading element and its link.
    pub anchor: String,
    /// Plain text of the heading, shortened for display.
    pub label: String,
}

/// Hands out unique heading ids in document order.
#[derive(Debug, Default)]
pub struct HeadingAnchors {
    used: BTreeSet<String>,
    /// Next suffix to try for a slug, so repeats resume instead of restarting.
    next: BTreeMap<String, usize>,
}

impl HeadingAnchors {
    /// Creates an empty set of ids.
    pub fn new() -> Self {
        Self::default()
    }

    /// Returns the id for one heading and remembers it as used.
    ///
    /// The first occurrence of a label keeps the plain slug; later occurrences
    /// get `-2`, `-3`, … skipping any id already handed out. Each slug keeps the
    /// suffix it reached, so a document that repeats one label stays linear: a
    /// hostile 1 MiB file must not compare every heading with every other.
    pub fn assign(&mut self, text: &str) -> String {
        let base = anchor_slug(text);
        let mut counter = self.next.get(&base).copied().unwrap_or(1);
        loop {
            // Counter 1 is the plain slug; 2 and up are the counted suffixes.
            let candidate = if counter == 1 {
                base.clone()
            } else {
                format!("{base}-{counter}")
            };
            if self.used.insert(candidate.clone()) {
                self.next
                    .insert(base, if counter == 1 { 2 } else { counter + 1 });
                return candidate;
            }
            counter += 1;
        }
    }
}

/// Builds the id for a heading label, without duplicate handling.
///
/// `anchor_slug("仕組み")` is `h-x4ed5-x7d44-x307f`, `anchor_slug("!!!")` is
/// [`EMPTY_HEADING_ANCHOR`] and `anchor_slug("Phase 4D")` is `h-phase-4d`.
pub fn anchor_slug(text: &str) -> String {
    let mut segments: Vec<String> = Vec::new();
    let mut current = String::new();
    for ch in text.chars() {
        if ch.is_ascii_alphanumeric() {
            current.push(ch.to_ascii_lowercase());
        } else if ch.is_alphanumeric() {
            if !current.is_empty() {
                segments.push(std::mem::take(&mut current));
            }
            let mut segment = String::new();
            let _ = write!(segment, "x{:x}", ch as u32);
            segments.push(segment);
        } else if !current.is_empty() {
            // Punctuation and whitespace only separate segments.
            segments.push(std::mem::take(&mut current));
        }
    }
    if !current.is_empty() {
        segments.push(current);
    }

    let mut slug = String::from(ANCHOR_PREFIX);
    for segment in segments {
        let extra = segment.len() + usize::from(slug.len() > ANCHOR_PREFIX.len());
        if slug.len() + extra > MAX_ANCHOR_SLUG_CHARS {
            break;
        }
        if slug.len() > ANCHOR_PREFIX.len() {
            slug.push('-');
        }
        slug.push_str(&segment);
    }
    if slug.len() == ANCHOR_PREFIX.len() {
        EMPTY_HEADING_ANCHOR.to_string()
    } else {
        slug
    }
}

/// Whether `id` is a fragment this viewer can use.
///
/// Only the generated form is accepted: the `h-` prefix, lower-case ASCII
/// letters, digits and single hyphens, at most [`MAX_ANCHOR_CHARS`] characters.
/// Anything else is ignored in the URL and rejected as a Markdown link, so a
/// hand-typed `#日本` or an encoded `#%E6%97%A5` can never become a link.
pub fn is_anchor_id(id: &str) -> bool {
    if id.len() > MAX_ANCHOR_CHARS {
        return false;
    }
    let Some(rest) = id.strip_prefix(ANCHOR_PREFIX) else {
        return false;
    };
    if rest.is_empty() || rest.starts_with('-') || rest.ends_with('-') || rest.contains("--") {
        return false;
    }
    rest.chars()
        .all(|ch| ch.is_ascii_lowercase() || ch.is_ascii_digit() || ch == '-')
}

/// Lists the headings a reader can jump to, in document order.
///
/// Only levels [`TOC_FIRST_LEVEL`] to [`TOC_LAST_LEVEL`] are listed, and a
/// heading without text is skipped because an empty link cannot be labelled.
pub fn table_of_contents(nodes: &[Node]) -> Vec<TocEntry> {
    let mut entries = Vec::new();
    for node in nodes {
        let Node::Heading {
            level,
            id,
            children,
        } = node
        else {
            continue;
        };
        if !(TOC_FIRST_LEVEL..=TOC_LAST_LEVEL).contains(level) {
            continue;
        }
        let label = collapse(&crate::plain_text(children));
        if label.is_empty() {
            continue;
        }
        entries.push(TocEntry {
            level: *level,
            anchor: id.clone(),
            label: shorten(&label),
        });
    }
    entries
}

/// Collapses whitespace so a multi-line heading fits on one line.
fn collapse(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Shortens a label to [`MAX_TOC_LABEL_CHARS`] characters plus an ellipsis.
fn shorten(label: &str) -> String {
    if label.chars().count() <= MAX_TOC_LABEL_CHARS {
        return label.to_string();
    }
    let mut short: String = label.chars().take(MAX_TOC_LABEL_CHARS).collect();
    short.push('…');
    short
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ascii_labels_become_readable_slugs() {
        assert_eq!(anchor_slug("Phase 4D"), "h-phase-4d");
        assert_eq!(anchor_slug("Getting started"), "h-getting-started");
        assert_eq!(anchor_slug("A/B (test)"), "h-a-b-test");
        assert_eq!(anchor_slug("  padded  "), "h-padded");
        assert_eq!(anchor_slug("2章"), "h-2-x7ae0");
    }

    #[test]
    fn japanese_labels_use_code_points() {
        assert_eq!(anchor_slug("仕組み"), "h-x4ed5-x7d44-x307f");
        assert_eq!(anchor_slug("相対リンク"), "h-x76f8-x5bfe-x30ea-x30f3-x30af");
        assert_eq!(anchor_slug("ｆｕｌｌ"), "h-xff46-xff55-xff4c-xff4c");
        assert!(is_anchor_id(&anchor_slug("相対リンク")));
    }

    #[test]
    fn symbol_only_and_empty_labels_use_the_fallback() {
        for text in ["", "   ", "!!!", "。、・", "---", "\u{3099}"] {
            assert_eq!(anchor_slug(text), EMPTY_HEADING_ANCHOR, "{text:?}");
        }
    }

    #[test]
    fn duplicates_and_collisions_get_counted_suffixes() {
        let mut anchors = HeadingAnchors::new();
        assert_eq!(
            anchors.assign("同じ見出し"),
            "h-x540c-x3058-x898b-x51fa-x3057"
        );
        assert_eq!(
            anchors.assign("同じ見出し"),
            "h-x540c-x3058-x898b-x51fa-x3057-2"
        );
        assert_eq!(
            anchors.assign("同じ見出し"),
            "h-x540c-x3058-x898b-x51fa-x3057-3"
        );

        // A later literal `-2` slug must not take an id already handed out.
        let mut anchors = HeadingAnchors::new();
        assert_eq!(anchors.assign("Notes"), "h-notes");
        assert_eq!(anchors.assign("Notes"), "h-notes-2");
        assert_eq!(anchors.assign("Notes 2"), "h-notes-2-2");
        assert_eq!(anchors.assign("Notes"), "h-notes-3");
    }

    #[test]
    fn empty_headings_do_not_collide_with_a_heading_named_section() {
        let mut anchors = HeadingAnchors::new();
        assert_eq!(anchors.assign(""), EMPTY_HEADING_ANCHOR);
        // `section` has the same slug as the fallback, so it moves to `-2`.
        assert_eq!(anchors.assign("section"), "h-section-2");
        assert_eq!(anchors.assign("section"), "h-section-3");
        assert_eq!(anchors.assign(""), "h-section-4");
    }

    #[test]
    fn long_labels_stop_at_a_segment_boundary() {
        let text = "日本語のとても長い見出し".repeat(10);
        let slug = anchor_slug(&text);
        assert!(slug.len() <= MAX_ANCHOR_SLUG_CHARS, "{}", slug.len());
        assert!(is_anchor_id(&slug), "{slug}");
        assert!(!slug.ends_with('-'));
        assert!(!slug.contains("--"));
        // The cap keeps whole code points only.
        for segment in slug.strip_prefix(ANCHOR_PREFIX).unwrap().split('-') {
            assert!(segment.starts_with('x'), "{segment}");
            let value = u32::from_str_radix(&segment[1..], 16).expect("hex segment");
            assert!(char::from_u32(value).is_some(), "{segment}");
        }
    }

    #[test]
    fn only_generated_ids_are_accepted_as_fragments() {
        for id in [
            "h-notes",
            "h-phase-4d",
            EMPTY_HEADING_ANCHOR,
            "h-x4ed5-x7d44-x307f-2",
        ] {
            assert!(is_anchor_id(id), "{id}");
        }
        for id in [
            "",
            "h-",
            "-h-x",
            "notes",
            "H-Notes",
            "h-Notes",
            "h--notes",
            "h-notes-",
            "h-日本",
            "%68-notes",
            "h-not es",
            "h-notes#top",
        ] {
            assert!(!is_anchor_id(id), "{id}");
        }
        assert!(!is_anchor_id(&format!(
            "h-{}",
            "a".repeat(MAX_ANCHOR_CHARS)
        )));
    }

    #[test]
    fn table_of_contents_lists_levels_two_and_three() {
        let nodes = crate::parse_markdown(
            "# Title\n\n## 仕組み\n\n### コード\n\n#### Deep\n\n## 仕組み\n\n## !!!\n",
        )
        .unwrap();
        let entries = table_of_contents(&nodes);
        let listed: Vec<(&str, &str)> = entries
            .iter()
            .map(|entry| (entry.anchor.as_str(), entry.label.as_str()))
            .collect();
        assert_eq!(
            listed,
            vec![
                ("h-x4ed5-x7d44-x307f", "仕組み"),
                ("h-x30b3-x30fc-x30c9", "コード"),
                ("h-x4ed5-x7d44-x307f-2", "仕組み"),
                (EMPTY_HEADING_ANCHOR, "!!!"),
            ]
        );
        assert_eq!(entries[1].level, 3);
    }

    #[test]
    fn table_of_contents_skips_headings_without_text() {
        let nodes = crate::parse_markdown("## ![](diagram.svg)\n\n## 見出し\n").unwrap();
        let entries = table_of_contents(&nodes);
        assert_eq!(entries.len(), 1);
        assert_eq!(entries[0].label, "見出し");
    }

    #[test]
    fn long_labels_are_shortened_for_display() {
        let heading = "長".repeat(MAX_TOC_LABEL_CHARS + 5);
        let nodes = crate::parse_markdown(&format!("## {heading}\n")).unwrap();
        let entries = table_of_contents(&nodes);
        assert_eq!(entries[0].label.chars().count(), MAX_TOC_LABEL_CHARS + 1);
        assert!(entries[0].label.ends_with('…'));
    }
}
