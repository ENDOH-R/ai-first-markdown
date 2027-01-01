use ai1stmd_core::{
    document_index, page_from_search, parse_document_index, DocumentEntry, DocumentPath,
    IndexError, MAX_INDEX_ENTRIES,
};

fn paths(entries: &[DocumentEntry]) -> Vec<&str> {
    entries.iter().map(|entry| entry.path.as_str()).collect()
}

fn titles(entries: &[DocumentEntry]) -> Vec<&str> {
    entries.iter().map(|entry| entry.title.as_str()).collect()
}

#[test]
fn shipped_indexes_list_every_document_in_written_order() {
    let cases = [
        (
            include_str!("../../../site/llms.txt"),
            [
                "index.md",
                "docs/overview.md",
                "docs/guide.md",
                "docs/next.md",
            ],
        ),
        (
            include_str!("../../../docs/demo-en/llms.txt"),
            [
                "index.md",
                "docs/overview.md",
                "docs/guide.md",
                "docs/next.md",
            ],
        ),
    ];
    for (markdown, expected) in cases {
        let entries = parse_document_index(markdown);
        assert_eq!(paths(&entries), expected);
        assert!(titles(&entries).iter().all(|title| !title.is_empty()));
    }
}

#[test]
fn every_index_entry_opens_through_the_page_parameter() {
    let entries = document_index(include_str!("../../../site/llms.txt").as_bytes()).unwrap();
    assert!(!entries.is_empty());
    for entry in entries {
        let search = format!("?page={}", entry.path.to_url());
        assert_eq!(page_from_search(&search).unwrap(), entry.path, "{search}");
        // The encoded form must survive a second, browser-style encoding pass.
        assert!(entry.path.to_url().is_ascii());
    }
}

#[test]
fn index_entries_never_leave_the_deployment_base() {
    let markdown = concat!(
        "## Documents\n\n",
        "- [Outside](../secret.md)\n",
        "- [Absolute](/etc/passwd.md)\n",
        "- [Remote](https://example.com/x.md)\n",
        "- [Asset](assets/flow.svg)\n",
        "- [Inside](./docs/guide.md)\n",
    );
    let entries = parse_document_index(markdown);
    assert_eq!(paths(&entries), vec!["docs/guide.md"]);
    assert_eq!(
        entries[0].path,
        DocumentPath::parse("docs/guide.md").unwrap()
    );
}

#[test]
fn linking_the_same_document_twice_keeps_the_first_label() {
    let markdown = "## Documents\n\n- [第一](docs/guide.md)\n- [Second](./docs/guide.md)\n- [次](docs/next.md)\n";
    let entries = parse_document_index(markdown);
    assert_eq!(titles(&entries), vec!["第一", "次"]);
    assert_eq!(paths(&entries), vec!["docs/guide.md", "docs/next.md"]);
}

#[test]
fn index_size_and_encoding_are_bounded() {
    assert_eq!(
        document_index(&[0xf0, 0x28, 0x8c, 0x28]),
        Err(IndexError::InvalidUtf8)
    );
    let oversized = format!("## Documents\n\n{}", "x".repeat(70 * 1024));
    assert!(matches!(
        document_index(oversized.as_bytes()),
        Err(IndexError::TooLarge { .. })
    ));
    let mut markdown = String::from("## Documents\n\n");
    for index in 0..(MAX_INDEX_ENTRIES * 2) {
        markdown.push_str(&format!("- [Doc {index}](docs/doc{index}.md)\n"));
    }
    assert_eq!(parse_document_index(&markdown).len(), MAX_INDEX_ENTRIES);
}
