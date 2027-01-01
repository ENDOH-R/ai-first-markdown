//! Language-specific viewer and core error messages.
//!
//! Every user-facing string is a field of [`Strings`]. The `JA` and `EN`
//! constants must initialize every field, so adding a message without both
//! translations fails to compile. The viewer selects a table from the HTML
//! `lang` attribute instead of rewriting Rust sources during packaging.

use ai1stmd_core::{DecodeError, PageError, ParseError, MAX_DOCUMENT_BYTES};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Lang {
    Ja,
    En,
}

/// Maps an HTML `lang` attribute to a supported viewer language.
///
/// Missing attributes default to Japanese. Values such as `en` and `en-US`
/// select English; every other value keeps the Japanese table.
pub fn language_from_attr(value: Option<&str>) -> Lang {
    let value = value.unwrap_or_default().to_ascii_lowercase();
    if value == "en" || value.starts_with("en-") {
        Lang::En
    } else {
        Lang::Ja
    }
}

macro_rules! define_strings {
    ($($name:ident),+ $(,)?) => {
        pub struct Strings {
            $(pub $name: &'static str,)+
        }

        impl Strings {
            /// Every message in this table, used by completeness tests.
            #[cfg(test)]
            pub fn all(&self) -> Vec<&'static str> {
                vec![$(self.$name),+]
            }
        }
    };
}

define_strings!(
    loading,
    source_file,
    documents_title,
    toc_title,
    heading_link,
    page_failure,
    init_failed,
    request_create_failed,
    fetch_timeout,
    fetch_failed,
    unexpected_response,
    http_status,
    body_missing,
    read_failed,
    size_limit,
    page_empty_value,
    page_duplicate,
    page_empty_segment,
    page_dot_segment,
    page_invalid_segment,
    page_not_markdown,
    page_invalid_percent,
    page_encoded_separator,
    page_encoded_residual_percent,
    page_backslash,
    page_control_character,
    page_invalid_utf8,
    decode_too_large,
    decode_invalid_utf8,
    parse_too_deep,
    search_label,
    search_placeholder,
    search_clear,
    search_results,
    search_empty,
    search_running,
    search_none,
    search_found,
    search_failed,
    search_truncated_index,
    search_truncated_bytes,
    theme_label,
    theme_auto,
    theme_light,
    theme_dark,
    copy_code,
    copy_done,
    copy_manual,
);

pub const JA: Strings = Strings {
    loading: "読み込み中…",
    source_file: "原文ファイル",
    documents_title: "文書一覧",
    toc_title: "このページの目次",
    heading_link: "この見出しへのリンク",
    page_failure: "ページを表示できません。{error}。",
    init_failed: "通信の初期化に失敗しました",
    request_create_failed: "文書の取得要求を作成できませんでした",
    fetch_timeout: "文書の取得がタイムアウトしました。",
    fetch_failed: "文書を取得できませんでした。リダイレクトは追跡しません。ネットワーク接続と配信設定を確認してください。",
    unexpected_response: "予期しない応答を受信しました",
    http_status: "文書を取得できませんでした（HTTP {status}）。",
    body_missing: "応答に本文がありません",
    read_failed: "応答を読み取れませんでした",
    size_limit: "文書が大きすぎます（上限 {max} バイト）。",
    page_empty_value: "page の値が空です",
    page_duplicate: "page が複数指定されています",
    page_empty_segment: "ページ指定に空の区間があります",
    page_dot_segment: "ページ指定に . または .. の区間は使えません",
    page_invalid_segment: "ページ指定に使えない文字があります",
    page_not_markdown: "ページ指定は小文字の .md で終わる必要があります",
    page_invalid_percent: "ページ指定に不正なパーセント表記があります",
    page_encoded_separator: "ページ指定に符号化された区切り文字があります",
    page_encoded_residual_percent: "ページ指定に二重に符号化されたパーセントがあります",
    page_backslash: "ページ指定に逆斜線があります",
    page_control_character: "ページ指定に制御文字があります",
    page_invalid_utf8: "ページ指定が正しいUTF-8ではありません",
    decode_too_large: "文書が大きすぎます（{size} バイト、上限 {max} バイト）",
    decode_invalid_utf8: "文書が UTF-8 として不正です",
    parse_too_deep: "文書のネストが深すぎます（上限 {limit} 段）",
    search_label: "文書を検索",
    search_placeholder: "文書名や本文を検索",
    search_clear: "検索を中止",
    search_results: "検索結果",
    search_empty: "文字を入力すると、一覧にある文書の名前と本文から探します。",
    search_running: "検索中…",
    search_none: "一致する文書はありません。",
    search_found: "{count} 件の文書が一致しました。",
    search_failed: "{count} 件の文書を取得できなかったため、結果は一部です。",
    search_truncated_index: "AI向け目次が上限（{max} 件）を超えているため、先頭の一覧だけを検索します。",
    search_truncated_bytes: "本文の読み込みが上限（{max} バイト）に達したため、一部の文書は検索していません。",
    theme_label: "テーマ",
    theme_auto: "自動",
    theme_light: "ライト",
    theme_dark: "ダーク",
    copy_code: "コピー",
    copy_done: "コピーしました",
    copy_manual: "手動で選択してください",
};

pub const EN: Strings = Strings {
    loading: "Loading…",
    source_file: "Source file",
    documents_title: "Documents",
    toc_title: "On this page",
    heading_link: "Link to this heading",
    page_failure: "Cannot display this page. {error}.",
    init_failed: "Could not initialize the request",
    request_create_failed: "Could not create a document request",
    fetch_timeout: "The document request timed out.",
    fetch_failed: "Could not load the document. Check your connection and hosting settings. Redirects are disabled.",
    unexpected_response: "Unexpected response",
    http_status: "Could not load the document (HTTP {status}).",
    body_missing: "The response body is missing",
    read_failed: "Could not read the response",
    size_limit: "Document too large (limit: {max} bytes).",
    page_empty_value: "Empty page parameter",
    page_duplicate: "Duplicate page parameter",
    page_empty_segment: "Empty path segment",
    page_dot_segment: "Dot segments are not allowed",
    page_invalid_segment: "Invalid character in the path",
    page_not_markdown: "The path must end in lowercase .md",
    page_invalid_percent: "Invalid percent encoding",
    page_encoded_separator: "Encoded path separator",
    page_encoded_residual_percent: "Double encoding is not allowed",
    page_backslash: "Backslashes are not allowed",
    page_control_character: "Control characters are not allowed",
    page_invalid_utf8: "The page value is not valid UTF-8",
    decode_too_large: "Document too large ({size} bytes, limit {max} bytes)",
    decode_invalid_utf8: "Invalid UTF-8",
    parse_too_deep: "Nesting exceeds {limit} levels",
    search_label: "Search documents",
    search_placeholder: "Search titles and text",
    search_clear: "Stop searching",
    search_results: "Search results",
    search_empty: "Type to search the names and text of the listed documents.",
    search_running: "Searching…",
    search_none: "No matching documents.",
    search_found: "Matching documents: {count}.",
    search_failed: "Some documents could not be loaded ({count}), so these results are incomplete.",
    search_truncated_index: "The AI index lists more than {max} documents, so only the first entries are searched.",
    search_truncated_bytes: "Reading stopped at the {max}-byte limit, so some documents were not searched.",
    theme_label: "Theme",
    theme_auto: "Auto",
    theme_light: "Light",
    theme_dark: "Dark",
    copy_code: "Copy",
    copy_done: "Copied",
    copy_manual: "Select the code manually",
};

pub fn strings(lang: Lang) -> &'static Strings {
    match lang {
        Lang::Ja => &JA,
        Lang::En => &EN,
    }
}

impl Strings {
    pub fn page_error(&self, error: &PageError) -> &'static str {
        match error {
            PageError::EmptyValue => self.page_empty_value,
            PageError::Duplicate => self.page_duplicate,
            PageError::EmptySegment => self.page_empty_segment,
            PageError::DotSegment => self.page_dot_segment,
            PageError::InvalidSegment => self.page_invalid_segment,
            PageError::NotMarkdown => self.page_not_markdown,
            PageError::InvalidPercent => self.page_invalid_percent,
            PageError::EncodedSeparator => self.page_encoded_separator,
            PageError::EncodedResidualPercent => self.page_encoded_residual_percent,
            PageError::Backslash => self.page_backslash,
            PageError::ControlCharacter => self.page_control_character,
            PageError::InvalidUtf8 => self.page_invalid_utf8,
        }
    }

    pub fn page_failure(&self, error: &PageError) -> String {
        self.page_failure.replace("{error}", self.page_error(error))
    }

    pub fn decode_error(&self, error: &DecodeError) -> String {
        match error {
            DecodeError::TooLarge { size } => self
                .decode_too_large
                .replace("{size}", &size.to_string())
                .replace("{max}", &MAX_DOCUMENT_BYTES.to_string()),
            DecodeError::InvalidUtf8 => self.decode_invalid_utf8.to_string(),
        }
    }

    pub fn parse_error(&self, error: &ParseError) -> String {
        match error {
            ParseError::TooDeep { limit } => {
                self.parse_too_deep.replace("{limit}", &limit.to_string())
            }
        }
    }

    pub fn http_status(&self, status: u16) -> String {
        self.http_status.replace("{status}", &status.to_string())
    }

    pub fn size_limit(&self) -> String {
        self.size_limit
            .replace("{max}", &MAX_DOCUMENT_BYTES.to_string())
    }

    pub fn search_found(&self, count: usize) -> String {
        self.search_found.replace("{count}", &count.to_string())
    }

    pub fn search_failed(&self, count: usize) -> String {
        self.search_failed.replace("{count}", &count.to_string())
    }

    pub fn search_truncated_index(&self, max: usize) -> String {
        self.search_truncated_index
            .replace("{max}", &max.to_string())
    }

    pub fn search_truncated_bytes(&self, max: usize) -> String {
        self.search_truncated_bytes
            .replace("{max}", &max.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn placeholders(message: &str) -> Vec<&str> {
        let mut found = Vec::new();
        let mut rest = message;
        while let Some(start) = rest.find('{') {
            let after = &rest[start + 1..];
            let Some(end) = after.find('}') else {
                break;
            };
            found.push(&after[..end]);
            rest = &after[end + 1..];
        }
        found.sort_unstable();
        found
    }

    #[test]
    fn language_is_selected_from_the_shell_attribute() {
        assert_eq!(language_from_attr(Some("ja")), Lang::Ja);
        assert_eq!(language_from_attr(Some("en")), Lang::En);
        assert_eq!(language_from_attr(Some("en-US")), Lang::En);
        assert_eq!(language_from_attr(None), Lang::Ja);
        assert_eq!(language_from_attr(Some("fr")), Lang::Ja);
    }

    #[test]
    fn every_message_has_a_distinct_translation() {
        let ja = JA.all();
        let en = EN.all();
        assert_eq!(ja.len(), en.len());
        for (ja, en) in ja.iter().zip(en.iter()) {
            assert!(!ja.is_empty());
            assert!(!en.is_empty());
            assert_ne!(ja, en, "untranslated message: {ja}");
            assert_eq!(
                placeholders(ja),
                placeholders(en),
                "placeholder mismatch: {ja} / {en}"
            );
        }
    }

    #[test]
    fn core_errors_are_translated_in_both_languages() {
        let errors = [
            PageError::EmptyValue,
            PageError::Duplicate,
            PageError::EmptySegment,
            PageError::DotSegment,
            PageError::InvalidSegment,
            PageError::NotMarkdown,
            PageError::InvalidPercent,
            PageError::EncodedSeparator,
            PageError::EncodedResidualPercent,
            PageError::Backslash,
            PageError::ControlCharacter,
            PageError::InvalidUtf8,
        ];
        for error in errors {
            assert_ne!(
                JA.page_error(&error),
                EN.page_error(&error),
                "untranslated page error: {error:?}"
            );
            assert!(JA.page_failure(&error).contains(JA.page_error(&error)));
            assert!(EN.page_failure(&error).contains(EN.page_error(&error)));
        }

        let too_large = DecodeError::TooLarge { size: 42 };
        assert!(JA.decode_error(&too_large).contains("42"));
        assert!(EN.decode_error(&too_large).contains("42"));
        assert_ne!(
            JA.decode_error(&DecodeError::InvalidUtf8),
            EN.decode_error(&DecodeError::InvalidUtf8)
        );
        assert_ne!(JA.decode_error(&too_large), EN.decode_error(&too_large));

        let deep = ParseError::TooDeep { limit: 7 };
        assert!(JA.parse_error(&deep).contains('7'));
        assert!(EN.parse_error(&deep).contains('7'));
    }

    #[test]
    fn formatted_messages_include_the_limit_and_status() {
        assert!(JA.size_limit().contains(&MAX_DOCUMENT_BYTES.to_string()));
        assert!(EN.size_limit().contains(&MAX_DOCUMENT_BYTES.to_string()));
        assert!(JA.http_status(404).contains("404"));
        assert!(EN.http_status(404).contains("404"));
    }
}
