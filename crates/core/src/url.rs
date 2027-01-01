//! URL policy for links and images embedded in Markdown.
//!
//! Phase 1 rules (documented in DESIGN.md 5.1):
//! - Links may be relative references (same origin) or absolute `http`/`https`.
//! - Images may only be relative references; external and `data:` images are rejected.
//! - Control characters, whitespace, backslashes and protocol-relative `//` are rejected.
//! - Percent escapes must be well formed; one round of decoding must not yield
//!   a separator (`/`, `\`), a control character, or a residual `%`. The escape
//!   decoder and the character rules are shared with the `page` value
//!   (`segment.rs`), so Japanese names behave the same in links and in the URL.
//!
//! Relative path resolution against the deployment base is a Phase 2 concern.

/// Where a URL appears; links and images have different policies.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UrlContext {
    Link,
    Image,
}

/// Returns the URL unchanged when it is allowed in `context`.
pub fn sanitize_url(raw: &str, context: UrlContext) -> Option<String> {
    if raw.is_empty() {
        return None;
    }
    if raw
        .chars()
        .any(|c| c.is_control() || c.is_whitespace() || c == '\\')
    {
        return None;
    }

    validate_percent_escapes(raw)?;

    if let Some(colon) = scheme_token(raw) {
        let scheme = &raw[..colon];
        if !is_scheme(scheme) {
            return None;
        }
        let is_web = scheme.eq_ignore_ascii_case("http") || scheme.eq_ignore_ascii_case("https");
        if !is_web {
            return None;
        }
        if context == UrlContext::Image {
            return None;
        }
        let rest = &raw[colon + 1..];
        if !rest.starts_with("//") {
            return None;
        }
        let authority = &rest[2..];
        if authority.is_empty()
            || authority.starts_with('/')
            || authority.starts_with('\\')
            || authority.starts_with('?')
            || authority.starts_with('#')
        {
            return None;
        }
        return Some(raw.to_string());
    }

    if raw.starts_with("//") {
        return None;
    }
    Some(raw.to_string())
}

/// Finds the position of the scheme delimiter, if the reference has one.
///
/// A colon only introduces a scheme when it appears before any `/`, `?` or `#`,
/// mirroring how browsers parse URLs.
fn scheme_token(raw: &str) -> Option<usize> {
    for (index, ch) in raw.char_indices() {
        match ch {
            ':' => return Some(index),
            '/' | '?' | '#' => return None,
            _ => {}
        }
    }
    None
}

fn is_scheme(scheme: &str) -> bool {
    let mut chars = scheme.chars();
    match chars.next() {
        Some(first) if first.is_ascii_alphabetic() => {}
        _ => return false,
    }
    chars.all(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '-' | '.'))
}

/// Validates percent escapes and inspects one round of decoding.
///
/// The decoded byte sequence must be valid UTF-8, must not contain control
/// characters, and must not introduce path separators or another `%`.
/// `segment::decode_escape` is the same decoder the `page` value uses, so a
/// name accepted here cannot be rejected there.
fn validate_percent_escapes(raw: &str) -> Option<()> {
    let bytes = raw.as_bytes();
    let mut decoded: Vec<u8> = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%' {
            let (value, next) = crate::segment::decode_escape(bytes, index).ok()?;
            decoded.push(value);
            index = next;
        } else {
            let ch = raw[index..].chars().next()?;
            let mut buffer = [0u8; 4];
            decoded.extend_from_slice(ch.encode_utf8(&mut buffer).as_bytes());
            index += ch.len_utf8();
        }
    }

    let text = std::str::from_utf8(&decoded).ok()?;
    if text.chars().any(|ch| ch.is_control()) {
        return None;
    }
    Some(())
}
