//! Phase 6A: `[[docs/guide.md]]` references between documents.
//!
//! A wikilink names a document by its deployment-base path, not by a path
//! relative to the current article, so `[[docs/guide.md]]` reaches the same
//! file from every page. The target first passes the entry policy of a normal
//! link ([`sanitize_url`]) and is then held to the stricter rules the `page`
//! parameter uses ([`DocumentPath`]), so a wikilink can neither drift from
//! what a Markdown link refuses nor name a file the shell could not show. The
//! generated URL is the same `./?page=…` shell URL a Markdown link would
//! produce.
//!
//! Everything the rules do not accept stays the characters the author wrote:
//! there is no guessing, no normalization and no network use. That keeps the
//! article readable as plain Markdown when the page has not opted in.
//!
//! - A nested path may omit `.md` (`[[docs/guide]]`); the extension is added
//!   only when the last segment has no extension at all.
//! - A document in the deployment root must write `.md` (`[[guide.md]]`),
//!   because `[[guide]]` cannot be told from a page name written by hand.
//! - Another extension (`docs/flow.svg`), an empty or repeated alias, a
//!   fragment, a query, an absolute path, a scheme, a `.`/`..` segment, a
//!   control character, an encoded separator or a double encoding is refused.

use crate::page::document_href;
use crate::segment::decode_segment;
use crate::url::{sanitize_url, UrlContext};
use crate::DocumentPath;

/// Returns the shell URL for the `[[…]]` source text, or `None` when the
/// reference must stay text.
///
/// `source` is the exact slice of the document the parser matched, so the
/// caller can keep it verbatim when this returns `None`.
pub(crate) fn href(source: &str) -> Option<String> {
    let body = source.strip_prefix("[[")?.strip_suffix("]]")?;
    let mut parts = body.split('|');
    let target = parts.next()?;
    let alias = parts.next();
    // `[[a|b|c]]` has no single alias: the reference is ambiguous, so it stays
    // as written instead of silently dropping the extra text.
    if parts.next().is_some() {
        return None;
    }
    if alias.is_some_and(|alias| alias.trim().is_empty()) {
        return None;
    }
    let path = document_path(target)?;
    Some(document_href(path.as_str()))
}

/// Completes the omitted `.md` and validates the result.
fn document_path(target: &str) -> Option<DocumentPath> {
    // Everything a normal link already refuses is refused here as well, so the
    // two entry points cannot drift apart as the URL policy grows.
    sanitize_url(target, UrlContext::Link)?;
    let last = target.rsplit('/').next()?;
    // The extension is judged on the decoded name, so an encoded spelling of
    // `.md` is still an extension and cannot turn into `….md.md`.
    let decoded = decode_segment(last).ok()?;
    let completed = if decoded.ends_with(".md") {
        target.to_string()
    } else if decoded.contains('.') || target == last {
        // Another suffix names another file; a root document has no folder
        // that could make its missing extension unambiguous.
        return None;
    } else {
        format!("{target}.md")
    };
    DocumentPath::parse(&completed).ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nested_paths_may_omit_the_extension() {
        assert_eq!(
            href("[[docs/guide]]").as_deref(),
            Some("./?page=docs/guide.md")
        );
        assert_eq!(
            href("[[docs/guide.md]]").as_deref(),
            Some("./?page=docs/guide.md")
        );
        assert_eq!(
            href("[[使い方/概要]]").as_deref(),
            Some("./?page=%E4%BD%BF%E3%81%84%E6%96%B9/%E6%A6%82%E8%A6%81.md")
        );
        // Encoded names are decoded once, like the `page` value.
        assert_eq!(
            href("[[docs/%E4%BE%8B]]").as_deref(),
            Some("./?page=docs/%E4%BE%8B.md")
        );
        assert_eq!(
            href("[[docs/guide%2Emd]]").as_deref(),
            Some("./?page=docs/guide.md")
        );
    }

    #[test]
    fn aliases_are_allowed_once_and_must_not_be_empty() {
        assert_eq!(
            href("[[docs/guide|使い方]]").as_deref(),
            Some("./?page=docs/guide.md")
        );
        assert_eq!(href("[[docs/guide|]]"), None);
        assert_eq!(href("[[docs/guide| ]]"), None);
        assert_eq!(href("[[docs/guide|a|b]]"), None);
        assert_eq!(href("[[docs/guide|a\\|b]]"), None);
    }

    #[test]
    fn targets_must_name_a_document_with_the_md_extension() {
        assert_eq!(href("[[guide]]"), None);
        assert_eq!(href("[[guide.md]]").as_deref(), Some("./?page=guide.md"));
        assert_eq!(href("[[docs/flow.svg]]"), None);
        // A suffix written as an escape names another file just the same.
        assert_eq!(href("[[docs/photo%2Epng]]"), None);
        assert_eq!(href("[[docs/guide.MD]]"), None);
        assert_eq!(href("[[docs/guide.]]"), None);
        assert_eq!(href("[[ ]]"), None);
        assert_eq!(href("[[]]"), None);
        assert_eq!(href("[[docs/]]"), None);
    }

    #[test]
    fn unsafe_and_foreign_targets_stay_text() {
        for source in [
            "[[../index.md]]",
            "[[./index.md]]",
            "[[docs/../index.md]]",
            "[[/index.md]]",
            "[[//example.org/index.md]]",
            "[[https://example.com/index.md]]",
            "[[mailto:a@example.com]]",
            "[[docs/guide.md?x=1]]",
            "[[docs/guide.md#h-top]]",
            "[[docs/g uide.md]]",
            "[[docs/g\u{7f}ide.md]]",
            "[[docs/a%2Fb.md]]",
            "[[docs/%2e%2e/index.md]]",
            "[[docs/%252e%252e/index.md]]",
            "[[docs/guide%252Emd]]",
            "[[docs/😀.md]]",
        ] {
            assert_eq!(href(source), None, "{source}");
        }
    }
}
