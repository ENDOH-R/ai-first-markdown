//! Search over the `llms.txt` navigation entries (Phase 5A).
//!
//! The browser owns fetching and the DOM; this module only decides what matches
//! and what a result looks like. Two rules matter for the reader:
//!
//! - A query is a plain substring, matched against the entry label and the raw
//!   Markdown. Only ASCII letters ignore case, because Japanese has no case and
//!   Unicode case folding would make the highlight disagree with the text.
//! - A snippet is cut on UTF-8 boundaries and bounded in Unicode scalar values,
//!   so a match inside a Japanese sentence or next to an emoji never panics and
//!   never splits a UTF-8 sequence.
//!
//! Nothing here normalizes Unicode: the bytes that are compared are the bytes
//! that are shown.

use crate::documents::MAX_INDEX_ENTRIES;

/// Largest number of documents one search may cover.
///
/// It is the index limit, so the search never looks at an entry the document
/// list does not also show.
pub const MAX_SEARCH_DOCUMENTS: usize = MAX_INDEX_ENTRIES;

/// Largest total of document bytes one search may hold, including the open
/// document. Bytes received, even for a failed or cancelled request, count, and
/// the viewer stops asking for more documents at this cap.
pub const MAX_SEARCH_BYTES: usize = 5 * 1024 * 1024;

/// Longest snippet kept around a match, in Unicode scalar values.
pub const MAX_SNIPPET_CHARS: usize = 160;

/// Unicode scalar values kept before the match inside a snippet.
///
/// Enough to show the sentence the match sits in without scrolling the list.
pub const SNIPPET_LEAD_CHARS: usize = 40;

/// Folds ASCII uppercase to lowercase and leaves every other byte alone.
///
/// The result has the same byte length as the input, so an offset found in the
/// folded text is also valid in the original.
pub fn fold_ascii(text: &str) -> String {
    text.to_ascii_lowercase()
}

/// Returns the query to search for, or `None` when the input is blank.
///
/// Only the ends are trimmed: inner spaces stay, so a reader can search for a
/// phrase.
pub fn query_needle(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }
    Some(fold_ascii(trimmed))
}

/// Byte offset of `needle` in `folded`, which must already be ASCII-folded.
///
/// An empty needle matches nowhere: a blank search is not a match for every
/// document.
pub fn find_folded(folded: &str, needle: &str) -> Option<usize> {
    if needle.is_empty() {
        return None;
    }
    folded.find(needle)
}

/// A bounded excerpt of a document around one match.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Snippet {
    /// Collapsed excerpt without ellipses.
    pub text: String,
    /// Whether text was dropped before the excerpt.
    pub cut_start: bool,
    /// Whether text was dropped after the excerpt.
    pub cut_end: bool,
}

impl Snippet {
    /// The excerpt as shown, with an ellipsis on each cut side.
    pub fn display(&self) -> String {
        let mut shown = String::with_capacity(self.text.len() + 6);
        if self.cut_start {
            shown.push('…');
        }
        shown.push_str(&self.text);
        if self.cut_end {
            shown.push('…');
        }
        shown
    }
}

/// One document that matched a query.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DocumentMatch {
    /// The label itself matched.
    pub in_title: bool,
    /// Evidence from the raw text, when the body matched too.
    pub snippet: Option<Snippet>,
}

/// Matches one document against an already folded query.
///
/// `folded_body` must be the ASCII-folded form of `body`; the caller keeps it
/// beside the text so a keystroke does not fold the same document again.
pub fn match_folded(
    needle: &str,
    title: &str,
    body: &str,
    folded_body: &str,
) -> Option<DocumentMatch> {
    if needle.is_empty() {
        return None;
    }
    let in_title = find_folded(&fold_ascii(title), needle).is_some();
    let snippet =
        find_folded(folded_body, needle).map(|start| snippet_at(body, start, needle.len()));
    if !in_title && snippet.is_none() {
        return None;
    }
    Some(DocumentMatch { in_title, snippet })
}

/// Matches one document, folding its body here.
pub fn match_document(needle: &str, title: &str, body: &str) -> Option<DocumentMatch> {
    match_folded(needle, title, body, &fold_ascii(body))
}

/// Excerpts `text` around the match at `start` with byte length `len`.
///
/// The result keeps at most [`MAX_SNIPPET_CHARS`] Unicode scalar values
/// including the match, starts [`SNIPPET_LEAD_CHARS`] values before it when
/// possible, and collapses whitespace so a match that spans lines still reads
/// as one line. Indices that are not UTF-8 boundaries are moved back.
pub fn snippet_at(text: &str, start: usize, len: usize) -> Snippet {
    let start = floor_char_boundary(text, start.min(text.len()));
    let end = floor_char_boundary(text, start.saturating_add(len).min(text.len()));
    let begin = lead_start(text, start);
    let matched = text[begin..end].chars().count();
    let stop = if matched >= MAX_SNIPPET_CHARS {
        // A query longer than one snippet: keep its head, not unbounded text.
        char_end(text, begin, MAX_SNIPPET_CHARS)
    } else {
        char_end(text, end, MAX_SNIPPET_CHARS - matched)
    };

    Snippet {
        text: collapse_whitespace(&text[begin..stop]),
        cut_start: begin > 0,
        cut_end: stop < text.len(),
    }
}

/// Byte index of the [`SNIPPET_LEAD_CHARS`]th Unicode scalar value before
/// `start`, or `start` when the text is shorter.
fn lead_start(text: &str, start: usize) -> usize {
    text[..start]
        .char_indices()
        .rev()
        .take(SNIPPET_LEAD_CHARS)
        .last()
        .map_or(start, |(index, _)| index)
}

/// Byte index just past `max_chars` Unicode scalar values that start at `from`.
fn char_end(text: &str, from: usize, max_chars: usize) -> usize {
    text[from..]
        .char_indices()
        .take(max_chars)
        .last()
        .map_or(from, |(offset, ch)| from + offset + ch.len_utf8())
}

/// Moves `index` back to the nearest UTF-8 boundary of `text`.
fn floor_char_boundary(text: &str, index: usize) -> usize {
    let mut index = index.min(text.len());
    while index > 0 && !text.is_char_boundary(index) {
        index -= 1;
    }
    index
}

/// Replaces every run of whitespace with one space and trims the ends.
fn collapse_whitespace(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut pending = false;
    for ch in text.chars() {
        if ch.is_whitespace() {
            pending = true;
            continue;
        }
        if pending && !out.is_empty() {
            out.push(' ');
        }
        pending = false;
        out.push(ch);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn needle(raw: &str) -> String {
        query_needle(raw).expect("query is not blank")
    }

    #[test]
    fn folding_touches_ascii_letters_only() {
        assert_eq!(
            fold_ascii("Guide GUIDE 123 ÄÖÜ äöü"),
            "guide guide 123 ÄÖÜ äöü"
        );
        // The folded text keeps the byte layout of the original.
        let text = "相対リンク Guide";
        assert_eq!(fold_ascii(text).len(), text.len());
    }

    #[test]
    fn blank_queries_have_no_needle() {
        assert_eq!(query_needle(""), None);
        assert_eq!(query_needle("   \n\t"), None);
        assert_eq!(query_needle("  リンク  "), Some("リンク".to_string()));
        assert_eq!(find_folded("abc", ""), None);
        assert_eq!(match_document("", "Home", "abc"), None);
    }

    #[test]
    fn japanese_is_matched_as_a_plain_substring() {
        let body = "# 利用ガイド\n\nこの文書は相対リンクの確認用です。\n";
        let found = match_document(&needle("相対リンク"), "利用ガイド", body).unwrap();
        assert!(!found.in_title);
        // The snippet reaches back into the heading and collapses its newlines.
        assert_eq!(
            found.snippet.as_ref().unwrap().text,
            "# 利用ガイド この文書は相対リンクの確認用です。"
        );
        // The label is searched too, as its own substring.
        let found = match_document(&needle("ガイド"), "利用ガイド", body).unwrap();
        assert!(found.in_title);
        assert!(match_document(&needle("絶対リンク"), "利用ガイド", body).is_none());
    }

    #[test]
    fn ascii_case_is_ignored_but_unicode_case_is_not() {
        let body = "The Guide explains Publishing.\n";
        assert!(match_document(&needle("GUIDE"), "Guide", body).is_some());
        assert!(match_document(&needle("guide"), "GUIDE", body).is_some());
        assert!(match_document(&needle("publ"), "Guide", body).is_some());
        // Only ASCII folds: a Japanese label with a Latin prefix still differs.
        assert!(match_document(&needle("ä"), "Ä", "Ä").is_none());
    }

    #[test]
    fn title_matches_are_reported_without_a_snippet() {
        let found = match_document(&needle("Checklist"), "Deployment checklist", "body").unwrap();
        assert!(found.in_title);
        assert!(found.snippet.is_none());
        let found = match_document(&needle("指南"), "Guide", "手順の指南書").unwrap();
        assert!(!found.in_title);
        assert!(found.snippet.is_some());
    }

    #[test]
    fn snippets_are_bounded_and_marked_on_both_cuts() {
        let body = format!("{}針{}", "あ".repeat(200), "い".repeat(200));
        let start = "あ".repeat(200).len();
        let snippet = snippet_at(&body, start, "針".len());
        assert!(snippet.cut_start && snippet.cut_end);
        assert_eq!(snippet.text.chars().count(), MAX_SNIPPET_CHARS);
        assert_eq!(snippet.text.chars().filter(|ch| *ch == '針').count(), 1);
        let shown = snippet.display();
        assert!(shown.starts_with('…') && shown.ends_with('…'));
        assert_eq!(shown.chars().count(), MAX_SNIPPET_CHARS + 2);
    }

    #[test]
    fn short_documents_are_shown_whole() {
        let body = "相対リンクの確認";
        let snippet = snippet_at(body, 0, "相対".len());
        assert_eq!(snippet.text, body);
        assert!(!snippet.cut_start && !snippet.cut_end);
        assert_eq!(snippet.display(), body);
    }

    #[test]
    fn snippet_keeps_the_lead_and_collapses_whitespace() {
        let body = "# 見出し\n\n行の途中に\n相対リンクがあり、\nその後に続きます。";
        let start = body.find("相対").unwrap();
        let snippet = snippet_at(body, start, "相対リンク".len());
        assert!(snippet.text.contains("相対リンク"));
        assert!(!snippet.text.contains('\n'));
        assert!(snippet.text.starts_with("# 見出し"), "{}", snippet.text);
    }

    #[test]
    fn snippet_indices_outside_characters_are_moved_back() {
        // A byte inside a three-byte character must not split it.
        let body = "日本語の本文です";
        let snippet = snippet_at(body, 2, 3);
        assert!(body.contains(&snippet.text), "{}", snippet.text);
        assert_eq!(snippet.text, body);
        // Out-of-range indices clamp instead of panicking.
        let snippet = snippet_at(body, 999, 999);
        assert_eq!(snippet.text, body);
        let snippet = snippet_at("", 0, 4);
        assert!(snippet.text.is_empty());
    }

    #[test]
    fn emoji_and_combining_marks_stay_whole() {
        let body = "🎉 絵文字の相対リンク 👨‍👩‍👧 です";
        let start = body.find("相対").unwrap();
        let snippet = snippet_at(body, start, "相対".len());
        assert!(snippet.text.contains("🎉"));
        assert!(snippet.text.contains("👨‍👩‍👧"));
        assert!(body.contains(&snippet.text));
    }

    #[test]
    fn a_query_longer_than_a_snippet_keeps_its_head() {
        let query = "あ".repeat(MAX_SNIPPET_CHARS + 40);
        let body = format!("{query}末尾");
        let snippet = snippet_at(&body, 0, query.len());
        assert_eq!(snippet.text.chars().count(), MAX_SNIPPET_CHARS);
        assert!(snippet.cut_end);
    }

    #[test]
    fn search_bounds_match_the_index_bounds() {
        assert_eq!(MAX_SEARCH_DOCUMENTS, MAX_INDEX_ENTRIES);
        assert_eq!(MAX_SEARCH_BYTES, 5 * 1024 * 1024);
        // The budget must be able to hold at least one largest document.
        const { assert!(MAX_SEARCH_BYTES > crate::MAX_DOCUMENT_BYTES) };
    }
}
