//! AI1stMD browser viewer.
//!
//! This crate only performs binding work: fetch the Markdown document, hand it
//! to `ai1stmd-core`, and build the DOM with `createElement`/`textContent`.
//! No HTML string is ever inserted into the page.

use ai1stmd_core::{
    decode_markdown, page_from_search, parse_markdown, resolve_links, Alignment, Node,
    MAX_DOCUMENT_BYTES, MAX_WIRE_BYTES,
};
use wasm_bindgen::prelude::*;
use wasm_bindgen::JsCast;
use wasm_bindgen_futures::JsFuture;
use web_sys::{
    AbortController, Document, Element, Headers, ReadableStreamDefaultReader, Request,
    RequestCache, RequestInit, RequestRedirect, Response, Window,
};

const STATUS_LOADING: &str = "読み込み中…";
const FETCH_TIMEOUT_MS: i32 = 30_000;

/// Entry point called from `bootstrap.js`.
#[wasm_bindgen]
pub async fn run() -> Result<(), JsValue> {
    let window = web_sys::window().ok_or_else(|| JsValue::from_str("window is unavailable"))?;
    let document = window
        .document()
        .ok_or_else(|| JsValue::from_str("document is unavailable"))?;

    let article = element(&document, "document")?;
    let source = element(&document, "source")?;
    let error_box = element(&document, "error")?;
    let rendered_button = element(&document, "rendered")?;
    let raw_button = element(&document, "raw")?;
    let raw_link = element(&document, "raw-link")?;

    set_viewer_state(&document, "running");
    article.set_text_content(Some(STATUS_LOADING));
    hide_error(&error_box);

    let search = window.location().search().unwrap_or_default();
    let page = match page_from_search(&search) {
        Ok(page) => page,
        Err(error) => {
            show_error(
                &document,
                &article,
                &error_box,
                &format!("ページを表示できません。{error}。"),
            );
            return Ok(());
        }
    };

    raw_link.set_attribute("href", page.as_str())?;
    raw_link.set_text_content(Some("原文ファイル"));
    let alternate = element(&document, "alternate")?;
    alternate.set_attribute("href", page.as_str())?;
    alternate.set_attribute("rel", "alternate")?;

    let document_url = format!("{}{}", base_path(&window), page.as_str());
    let bytes = match fetch_document(&window, &document_url).await {
        Ok(bytes) => bytes,
        Err(message) => {
            show_error(&document, &article, &error_box, &message);
            return Ok(());
        }
    };

    let markdown = match decode_markdown(&bytes) {
        Ok(markdown) => markdown,
        Err(error) => {
            show_error(&document, &article, &error_box, &error.to_string());
            return Ok(());
        }
    };

    let mut nodes = match parse_markdown(&markdown) {
        Ok(nodes) => nodes,
        Err(error) => {
            show_error(&document, &article, &error_box, &error.to_string());
            return Ok(());
        }
    };
    resolve_links(&mut nodes, &page);

    article.set_text_content(Some(""));
    render_nodes(&document, &article, &nodes);
    source.set_text_content(Some(&markdown));
    if let Some(title) = first_heading(&nodes) {
        document.set_title(&title);
    }
    hide_error(&error_box);
    install_toggles(&article, &source, &rendered_button, &raw_button);
    enable_toggles(&rendered_button, &raw_button);
    set_viewer_state(&document, "ready");
    Ok(())
}

async fn fetch_document(window: &Window, document_url: &str) -> Result<Vec<u8>, String> {
    let controller =
        AbortController::new().map_err(|_| "通信の初期化に失敗しました".to_string())?;

    let init = RequestInit::new();
    init.set_method("GET");
    init.set_cache(RequestCache::NoCache);
    init.set_redirect(RequestRedirect::Error);
    let signal = controller.signal();
    init.set_signal(Some(&signal));

    let headers = Headers::new().map_err(|_| "通信の初期化に失敗しました".to_string())?;
    headers
        .set("Accept", "text/markdown, text/plain;q=0.9")
        .map_err(|_| "通信の初期化に失敗しました".to_string())?;
    init.set_headers(&headers);

    let request = Request::new_with_str_and_init(document_url, &init)
        .map_err(|_| "文書の取得要求を作成できませんでした".to_string())?;

    let timeout_controller = controller.clone();
    let timeout = Closure::<dyn FnMut()>::new(move || timeout_controller.abort());
    let handle = window
        .set_timeout_with_callback_and_timeout_and_arguments_0(
            timeout.as_ref().unchecked_ref(),
            FETCH_TIMEOUT_MS,
        )
        .map_err(|_| "通信の初期化に失敗しました".to_string())?;

    let result = load_response(window, &request, &controller).await;
    window.clear_timeout_with_handle(handle);
    drop(timeout);
    result
}

async fn load_response(
    window: &Window,
    request: &Request,
    controller: &AbortController,
) -> Result<Vec<u8>, String> {
    let response = JsFuture::from(window.fetch_with_request(request))
        .await
        .map_err(|_| {
            if controller.signal().aborted() {
                "文書の取得がタイムアウトしました。".to_string()
            } else {
                "文書を取得できませんでした。リダイレクトは追跡しません。ネットワーク接続と配信設定を確認してください。"
                    .to_string()
            }
        })?;
    let response: Response = response
        .dyn_into()
        .map_err(|_| "予期しない応答を受信しました".to_string())?;

    if !response.ok() {
        return Err(format!(
            "文書を取得できませんでした（HTTP {}）。",
            response.status()
        ));
    }

    if declared_length_exceeds(&response.headers()) {
        return Err(size_error());
    }

    let body = response
        .body()
        .ok_or_else(|| "応答に本文がありません".to_string())?;
    let reader: ReadableStreamDefaultReader = body
        .get_reader()
        .dyn_into()
        .map_err(|_| "応答を読み取れませんでした".to_string())?;

    let mut bytes: Vec<u8> = Vec::new();
    loop {
        let chunk = JsFuture::from(reader.read())
            .await
            .map_err(|_| "応答を読み取れませんでした".to_string())?;
        if read_result_done(&chunk) {
            break;
        }
        let value = js_sys::Reflect::get(&chunk, &JsValue::from_str("value"))
            .map_err(|_| "応答を読み取れませんでした".to_string())?;
        let chunk_bytes = value
            .dyn_into::<js_sys::Uint8Array>()
            .map_err(|_| "応答を読み取れませんでした".to_string())?;
        let len = chunk_bytes.length() as usize;
        if chunk_exceeds_limit(bytes.len(), len) {
            let _ = reader.cancel();
            return Err(size_error());
        }
        let start = bytes.len();
        bytes.resize(start + len, 0);
        chunk_bytes.copy_to(&mut bytes[start..]);
    }

    Ok(bytes)
}

fn declared_length_exceeds(headers: &Headers) -> bool {
    // Fetch delivers decoded bytes, but Content-Length counts encoded bytes.
    if headers.has("content-encoding").unwrap_or(true) {
        return false;
    }
    match headers.get("content-length") {
        Ok(Some(value)) => declared_length_limit_exceeded(Some(&value)),
        _ => false,
    }
}

fn declared_length_limit_exceeded(header: Option<&str>) -> bool {
    header
        .and_then(|value| value.trim().parse::<u64>().ok())
        .is_some_and(|value| value > MAX_WIRE_BYTES as u64)
}

fn chunk_exceeds_limit(received: usize, incoming: usize) -> bool {
    incoming > MAX_WIRE_BYTES - received
}

fn read_result_done(chunk: &JsValue) -> bool {
    js_sys::Reflect::get(chunk, &JsValue::from_str("done"))
        .ok()
        .and_then(|value| value.as_bool())
        .unwrap_or(false)
}

fn size_error() -> String {
    format!("文書が大きすぎます（上限 {MAX_DOCUMENT_BYTES} バイト）。")
}

/// Directory of the HTML shell, always ending with `/`.
///
/// `https://example.com/project/` and
/// `https://example.com/project/index.html` both yield `/project/`.
fn base_path(window: &Window) -> String {
    base_path_from_pathname(&window.location().pathname().unwrap_or_default())
}

fn base_path_from_pathname(pathname: &str) -> String {
    if pathname.is_empty() {
        return "/".to_string();
    }
    if pathname.ends_with('/') {
        return pathname.to_string();
    }
    match pathname.rfind('/') {
        Some(index) => pathname[..=index].to_string(),
        None => "/".to_string(),
    }
}

fn element(document: &Document, id: &str) -> Result<Element, JsValue> {
    document
        .get_element_by_id(id)
        .ok_or_else(|| JsValue::from_str(&format!("missing element #{id}")))
}

fn show_error(document: &Document, article: &Element, error_box: &Element, message: &str) {
    article.set_text_content(Some(""));
    error_box.set_text_content(Some(message));
    let _ = error_box.remove_attribute("hidden");
    set_viewer_state(document, "ready");
}

fn hide_error(error_box: &Element) {
    error_box.set_text_content(Some(""));
    let _ = error_box.set_attribute("hidden", "");
}

fn set_viewer_state(document: &Document, state: &str) {
    if let Some(root) = document.document_element() {
        let _ = root.set_attribute("data-viewer", state);
    }
}

fn enable_toggles(rendered_button: &Element, raw_button: &Element) {
    let _ = rendered_button.remove_attribute("disabled");
    let _ = raw_button.remove_attribute("disabled");
}

fn install_toggles(
    article: &Element,
    source: &Element,
    rendered_button: &Element,
    raw_button: &Element,
) {
    let rendered_view = View::new(article, source, rendered_button, raw_button);
    let rendered_handler = Closure::<dyn FnMut()>::new(move || rendered_view.set_raw(false));
    let _ = rendered_button
        .add_event_listener_with_callback("click", rendered_handler.as_ref().unchecked_ref());
    // The page owns these handlers for its lifetime; forgetting avoids
    // complicated drop order between JS and Rust.
    rendered_handler.forget();

    let raw_view = View::new(article, source, rendered_button, raw_button);
    let raw_handler = Closure::<dyn FnMut()>::new(move || raw_view.set_raw(true));
    let _ =
        raw_button.add_event_listener_with_callback("click", raw_handler.as_ref().unchecked_ref());
    raw_handler.forget();
}

struct View {
    article: Element,
    source: Element,
    rendered_button: Element,
    raw_button: Element,
}

impl View {
    fn new(
        article: &Element,
        source: &Element,
        rendered_button: &Element,
        raw_button: &Element,
    ) -> Self {
        Self {
            article: article.clone(),
            source: source.clone(),
            rendered_button: rendered_button.clone(),
            raw_button: raw_button.clone(),
        }
    }

    fn set_raw(&self, raw: bool) {
        if raw {
            let _ = self.article.set_attribute("hidden", "");
            let _ = self.source.remove_attribute("hidden");
        } else {
            let _ = self.article.remove_attribute("hidden");
            let _ = self.source.set_attribute("hidden", "");
        }
        let _ = self
            .rendered_button
            .set_attribute("aria-pressed", if raw { "false" } else { "true" });
        let _ = self
            .raw_button
            .set_attribute("aria-pressed", if raw { "true" } else { "false" });
    }
}

fn render_nodes(document: &Document, parent: &Element, nodes: &[Node]) {
    for node in nodes {
        render_node(document, parent, node);
    }
}

fn render_node(document: &Document, parent: &Element, node: &Node) {
    match node {
        Node::Heading { level, children } => {
            let element = create(document, &format!("h{level}"));
            render_nodes(document, &element, children);
            append(parent, &element);
        }
        Node::Paragraph(children) => {
            let element = create(document, "p");
            render_nodes(document, &element, children);
            append(parent, &element);
        }
        Node::BlockQuote(children) => {
            let element = create(document, "blockquote");
            render_nodes(document, &element, children);
            append(parent, &element);
        }
        Node::List {
            ordered,
            start,
            items,
        } => {
            let element = create(document, if *ordered { "ol" } else { "ul" });
            if *ordered {
                let _ = element.set_attribute("start", &start.to_string());
            }
            for item in items {
                let li = create(document, "li");
                render_nodes(document, &li, item);
                append(&element, &li);
            }
            append(parent, &element);
        }
        Node::CodeBlock { lang, text } => {
            let pre = create(document, "pre");
            let code = create(document, "code");
            if let Some(lang) = lang {
                let _ = code.set_attribute("class", &format!("language-{lang}"));
            }
            code.set_text_content(Some(text));
            append(&pre, &code);
            append(parent, &pre);
        }
        Node::Table {
            alignments,
            head,
            rows,
        } => {
            let wrapper = create(document, "div");
            let _ = wrapper.set_attribute("class", "table-wrap");
            let table = create(document, "table");
            if !head.is_empty() {
                let thead = create(document, "thead");
                render_rows(document, &thead, head, alignments, "th");
                append(&table, &thead);
            }
            if !rows.is_empty() {
                let tbody = create(document, "tbody");
                render_rows(document, &tbody, rows, alignments, "td");
                append(&table, &tbody);
            }
            append(&wrapper, &table);
            append(parent, &wrapper);
        }
        Node::Rule => append(parent, &create(document, "hr")),
        Node::TaskMarker(checked) => {
            let input = create(document, "input");
            let _ = input.set_attribute("type", "checkbox");
            let _ = input.set_attribute("disabled", "");
            if *checked {
                let _ = input.set_attribute("checked", "");
            }
            append(parent, &input);
        }
        Node::Text(text) => {
            let node = document.create_text_node(text);
            let _ = parent.append_child(&node);
        }
        Node::Code(text) => {
            let code = create(document, "code");
            code.set_text_content(Some(text));
            append(parent, &code);
        }
        Node::Emphasis(children) => {
            let element = create(document, "em");
            render_nodes(document, &element, children);
            append(parent, &element);
        }
        Node::Strong(children) => {
            let element = create(document, "strong");
            render_nodes(document, &element, children);
            append(parent, &element);
        }
        Node::Strikethrough(children) => {
            let element = create(document, "del");
            render_nodes(document, &element, children);
            append(parent, &element);
        }
        Node::Link {
            href,
            title,
            children,
        } => {
            let element = create(document, "a");
            let _ = element.set_attribute("href", href);
            if let Some(title) = title {
                let _ = element.set_attribute("title", title);
            }
            let scheme = href.to_ascii_lowercase();
            if scheme.starts_with("https://") || scheme.starts_with("http://") {
                let _ = element.set_attribute("rel", "noopener noreferrer");
            }
            render_nodes(document, &element, children);
            append(parent, &element);
        }
        Node::Image { src, alt, title } => {
            let element = create(document, "img");
            let _ = element.set_attribute("src", src);
            let _ = element.set_attribute("alt", alt);
            let _ = element.set_attribute("loading", "lazy");
            if let Some(title) = title {
                let _ = element.set_attribute("title", title);
            }
            append(parent, &element);
        }
        Node::SoftBreak => {
            let node = document.create_text_node(" ");
            let _ = parent.append_child(&node);
        }
        Node::HardBreak => append(parent, &create(document, "br")),
    }
}

fn render_rows(
    document: &Document,
    parent: &Element,
    rows: &[ai1stmd_core::Row],
    alignments: &[Alignment],
    cell_tag: &str,
) {
    for row in rows {
        let tr = create(document, "tr");
        for (index, cell) in row.iter().enumerate() {
            let cell_element = create(document, cell_tag);
            if let Some(alignment) = alignments.get(index) {
                apply_alignment(&cell_element, alignment);
            }
            render_nodes(document, &cell_element, cell);
            append(&tr, &cell_element);
        }
        append(parent, &tr);
    }
}

fn apply_alignment(element: &Element, alignment: &Alignment) {
    let class = match alignment {
        Alignment::None => return,
        Alignment::Left => "align-left",
        Alignment::Center => "align-center",
        Alignment::Right => "align-right",
    };
    let _ = element.set_attribute("class", class);
}

fn create(document: &Document, tag: &str) -> Element {
    document.create_element(tag).unwrap_or_else(|_| {
        document
            .create_element("span")
            .expect("span is a valid tag")
    })
}

fn append(parent: &Element, child: &Element) {
    let _ = parent.append_child(child);
}

fn first_heading(nodes: &[Node]) -> Option<String> {
    nodes.iter().find_map(|node| match node {
        Node::Heading { level: 1, children } => {
            let text = text_content(children);
            let text = text.trim();
            if text.is_empty() {
                None
            } else {
                Some(text.to_string())
            }
        }
        _ => None,
    })
}

fn text_content(nodes: &[Node]) -> String {
    let mut out = String::new();
    append_text(nodes, &mut out);
    out
}

fn append_text(nodes: &[Node], out: &mut String) {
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
            | Node::Link { children, .. } => append_text(children, out),
            Node::Image { alt, .. } => out.push_str(alt),
            Node::List { items, .. } => {
                for item in items {
                    append_text(item, out);
                }
            }
            Node::CodeBlock { text, .. } => out.push_str(text),
            Node::Table { head, rows, .. } => {
                for row in head.iter().chain(rows.iter()) {
                    for cell in row {
                        append_text(cell, out);
                    }
                }
            }
            Node::Rule | Node::TaskMarker(_) => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ai1stmd_core::DocumentPath;

    #[test]
    fn content_length_boundaries() {
        assert!(!declared_length_limit_exceeded(None));
        assert!(!declared_length_limit_exceeded(Some("")));
        assert!(!declared_length_limit_exceeded(Some("not a number")));
        assert!(!declared_length_limit_exceeded(Some(
            &MAX_WIRE_BYTES.to_string()
        )));
        assert!(declared_length_limit_exceeded(Some(
            &(MAX_WIRE_BYTES + 1).to_string()
        )));
    }

    #[test]
    fn stream_limit_boundaries() {
        assert!(!chunk_exceeds_limit(1, MAX_WIRE_BYTES - 1));
        assert!(chunk_exceeds_limit(1, MAX_WIRE_BYTES));
        assert!(chunk_exceeds_limit(1, usize::MAX));
    }

    #[test]
    fn deployment_base_paths() {
        assert_eq!(base_path_from_pathname("/"), "/");
        assert_eq!(base_path_from_pathname("/project/"), "/project/");
        assert_eq!(base_path_from_pathname("/project/index.html"), "/project/");
        assert_eq!(base_path_from_pathname("/project/index.htm"), "/project/");
        assert_eq!(base_path_from_pathname("/index.html"), "/");
        assert_eq!(base_path_from_pathname(""), "/");
    }

    #[test]
    fn page_parameter_selects_document_path() {
        let page = page_from_search("?page=docs/guide.md").unwrap();
        assert_eq!(page.as_str(), "docs/guide.md");
        assert!(page_from_search("?page=../x.md").is_err());
        assert!(page_from_search("?page=a.md&page=b.md").is_err());
    }

    #[test]
    fn local_links_are_resolved_for_the_document() {
        let current = DocumentPath::parse("docs/guide.md").unwrap();
        let mut nodes = parse_markdown("[next](./next.md) ![fig](../assets/flow.svg)").unwrap();
        resolve_links(&mut nodes, &current);
        match &nodes[0] {
            Node::Paragraph(children) => {
                assert!(
                    matches!(&children[0], Node::Link { href, .. } if href == "./?page=docs/next.md")
                );
                assert!(
                    matches!(&children[2], Node::Image { src, .. } if src == "assets/flow.svg")
                );
            }
            other => panic!("expected paragraph, got {other:?}"),
        }
    }
}
