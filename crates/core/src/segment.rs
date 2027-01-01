//! Shared path-segment rules for document paths and Markdown references.
//!
//! Phase 4B (DESIGN.md 5.1) keeps one implementation for the `page` query value
//! (`page.rs`) and for the references embedded in Markdown (`url.rs`):
//!
//! - Percent escapes are decoded exactly once and must be well formed. An
//!   escape may not produce `/`, `\`, another `%` or a control byte.
//! - The decoded bytes must be valid UTF-8; a residual control character is
//!   rejected after decoding as well, so an encoded C1 control cannot pass.
//! - A name may use ASCII letters, digits, `-`, `_` and `.`, plus Japanese
//!   hiragana, katakana, the long vowel mark and Han ideographs. Combining marks
//!   and every other character (spaces, emoji, kana punctuation, Latin-1
//!   letters) are rejected.
//! - Nothing is normalized: the bytes in the URL always name the file that is
//!   actually on the server, so two look-alike spellings stay distinct.
//! - Generated URLs encode every segment on output, so a space-free ASCII path
//!   is unchanged while a Japanese path becomes `%E4%BD%BF...`.

use std::fmt::Write;

/// Why a path segment is not usable.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum SegmentError {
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
    /// The decoded bytes are not valid UTF-8.
    InvalidUtf8,
    /// The segment is empty.
    Empty,
    /// The segment is `.` or `..`.
    Dot,
    /// A character outside the allowed set is present.
    InvalidChar,
}

/// Decodes one path segment exactly once.
pub(crate) fn decode_segment(raw: &str) -> Result<String, SegmentError> {
    let bytes = raw.as_bytes();
    let mut decoded = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        match bytes[index] {
            b'%' => {
                let (value, next) = decode_escape(bytes, index)?;
                decoded.push(value);
                index = next;
            }
            b'\\' => return Err(SegmentError::Backslash),
            byte @ (0x00..=0x1f | 0x7f) => {
                let _ = byte;
                return Err(SegmentError::ControlCharacter);
            }
            byte => {
                decoded.push(byte);
                index += 1;
            }
        }
    }
    let text = String::from_utf8(decoded).map_err(|_| SegmentError::InvalidUtf8)?;
    if text.chars().any(char::is_control) {
        return Err(SegmentError::ControlCharacter);
    }
    Ok(text)
}

/// Decodes the escape at `index` and returns the byte plus the next position.
pub(crate) fn decode_escape(bytes: &[u8], index: usize) -> Result<(u8, usize), SegmentError> {
    let high = bytes
        .get(index + 1)
        .and_then(|byte| hex_value(*byte))
        .ok_or(SegmentError::InvalidPercent)?;
    let low = bytes
        .get(index + 2)
        .and_then(|byte| hex_value(*byte))
        .ok_or(SegmentError::InvalidPercent)?;
    match (high << 4) | low {
        b'/' | b'\\' => Err(SegmentError::EncodedSeparator),
        b'%' => Err(SegmentError::EncodedResidualPercent),
        0x00..=0x1f | 0x7f => Err(SegmentError::ControlCharacter),
        value => Ok((value, index + 3)),
    }
}

/// Applies the character rules to one decoded segment.
pub(crate) fn validate_segment(segment: &str) -> Result<(), SegmentError> {
    if segment.is_empty() {
        return Err(SegmentError::Empty);
    }
    if segment == "." || segment == ".." {
        return Err(SegmentError::Dot);
    }
    let mut chars = segment.chars();
    let first = chars.next().expect("non-empty segment");
    if !is_segment_start(first) {
        return Err(SegmentError::InvalidChar);
    }
    if !chars.all(is_segment_continue) {
        return Err(SegmentError::InvalidChar);
    }
    Ok(())
}

/// Percent-encodes one segment for use in a generated URL.
pub(crate) fn encode_segment(segment: &str) -> String {
    let mut encoded = String::with_capacity(segment.len());
    for &byte in segment.as_bytes() {
        match byte {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' => {
                encoded.push(char::from(byte));
            }
            _ => {
                let _ = write!(encoded, "%{byte:02X}");
            }
        }
    }
    encoded
}

/// Percent-encodes a `/`-separated path, segment by segment.
pub(crate) fn encode_path(path: &str) -> String {
    path.split('/')
        .map(encode_segment)
        .collect::<Vec<_>>()
        .join("/")
}

fn is_segment_start(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '-' || c == '_' || is_japanese_letter(c)
}

fn is_segment_continue(c: char) -> bool {
    is_segment_start(c) || c == '.'
}

/// Japanese letters a file name may contain (DESIGN.md 5.1).
///
/// The ranges exclude combining marks (U+3099, U+309A), kana punctuation such
/// as U+30FB, and everything that is not hiragana, katakana, the long vowel mark
/// or a Han ideograph.
fn is_japanese_letter(c: char) -> bool {
    matches!(
        c as u32,
        0x3041..=0x3096      // ひらがな
            | 0x309D..=0x309F // ひらがなの繰り返し記号
            | 0x30A1..=0x30FA // カタカナ
            | 0x30FC..=0x30FF // 長音符とカタカナの繰り返し記号
            | 0x3400..=0x4DBF // 漢字（CJK拡張A）
            | 0x4E00..=0x9FFF // 漢字（CJK統合漢字）
    )
}

fn hex_value(byte: u8) -> Option<u8> {
    match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        b'A'..=b'F' => Some(byte - b'A' + 10),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn japanese_letters_are_letters_and_punctuation_is_not() {
        for c in [
            'あ', 'ん', 'ア', 'ー', '漢', '字', '㐂', 'ゝ', 'ゞ', 'ヽ', 'ヾ', 'ヿ',
        ] {
            assert!(is_japanese_letter(c), "{c}");
        }
        for c in [
            '・', '、', '。', '\u{3099}', '\u{309A}', '\u{309B}', 'Ａ', 'é', '😀',
        ] {
            assert!(!is_japanese_letter(c), "{c}");
        }
    }

    #[test]
    fn encoding_round_trips_through_the_shared_decoder() {
        for name in ["docs/使い方.md", "コーヒー/概要2.md", "index.md"] {
            let encoded = encode_path(name);
            let decoded: Vec<String> = encoded
                .split('/')
                .map(|part| decode_segment(part).expect("decodable"))
                .collect();
            assert_eq!(decoded.join("/"), name);
            for part in encoded.split('/') {
                assert!(part.is_ascii(), "{part}");
            }
        }
        assert_eq!(
            encode_path("docs/使い方.md"),
            "docs/%E4%BD%BF%E3%81%84%E6%96%B9.md"
        );
    }
}
