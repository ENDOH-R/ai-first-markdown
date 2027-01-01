//! AI1stMD browser viewer.
//!
//! This crate only performs binding work: fetch the Markdown document, hand it
//! to `ai1stmd-core`, and build the DOM with `createElement`/`textContent`.
//! No HTML string is ever inserted into the page.

mod i18n;

use ai1stmd_core::{
    decode_markdown, document_index, is_anchor_id, page_from_search, parse_markdown, resolve_links,
    table_of_contents, Alignment, DocumentEntry, DocumentPath, Node, MAX_INDEX_BYTES,
    MAX_WIRE_BYTES,
};
use i18n::{language_from_attr, strings, Strings};
use std::cell::RefCell;
use std::rc::Rc;
use wasm_bindgen::prelude::*;
use wasm_bindgen::JsCast;
use wasm_bindgen_futures::JsFuture;
use web_sys::{
    AbortController, Document, Element, Headers, ReadableStreamDefaultReader, Request,
    RequestCache, RequestInit, RequestRedirect, Response, Window,
};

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

    let lang_attr = document
        .document_element()
        .and_then(|root| root.get_attribute("lang"));
    let text = strings(language_from_attr(lang_attr.as_deref()));

    set_viewer_state(&document, "running");
    article.set_text_content(Some(text.loading));
    hide_error(&error_box);

    let search = window.location().search().unwrap_or_default();
    let page = match page_from_search(&search) {
        Ok(page) => page,
        Err(error) => {
            show_error(&document, &article, &error_box, &text.page_failure(&error));
            return Ok(());
        }
    };

    // Segment-encoded so the href and the fetch name the deployed bytes.
    let page_url = page.to_url();
    raw_link.set_attribute("href", &page_url)?;
    raw_link.set_text_content(Some(text.source_file));
    let alternate = element(&document, "alternate")?;
    alternate.set_attribute("href", &page_url)?;
    alternate.set_attribute("rel", "alternate")?;

    // The index is fetched beside the document and drawn when it arrives, so a
    // missing or slow `llms.txt` never delays the article.
    let base = base_path(&window);
    start_document_nav(&window, &document, &base, &page, text);

    let document_url = format!("{base}{page_url}");
    let bytes = match fetch_document(&window, &document_url, text).await {
        Ok(bytes) => bytes,
        Err(message) => {
            show_error(&document, &article, &error_box, &message);
            return Ok(());
        }
    };

    let markdown = match decode_markdown(&bytes) {
        Ok(markdown) => markdown,
        Err(error) => {
            show_error(&document, &article, &error_box, &text.decode_error(&error));
            return Ok(());
        }
    };

    let mut nodes = match parse_markdown(&markdown) {
        Ok(nodes) => nodes,
        Err(error) => {
            show_error(&document, &article, &error_box, &text.parse_error(&error));
            return Ok(());
        }
    };
    resolve_links(&mut nodes, &page);

    article.set_text_content(Some(""));
    render_nodes(&document, &article, &nodes, text);
    source.set_text_content(Some(&markdown));
    if let Some(title) = first_heading(&nodes) {
        document.set_title(&title);
    }
    hide_error(&error_box);
    // R4: the article is drawn before its images have a height, so an image
    // above the target moves the heading after the first jump. The viewer keeps
    // the heading while the reader leaves the page alone, and repeats the jump
    // on every image load and failure.
    let follow = AnchorFollow::new(&window, &document, &article);
    follow.watch_reader()?;
    install_toggles(&article, &source, &rendered_button, &raw_button, &follow);
    enable_toggles(&rendered_button, &raw_button);

    // Phase 4D: the same ids drive the headings, their links and the list.
    let contents = render_contents(&window, &document, &nodes, text)?;
    let anchor = requested_anchor(&window);
    set_active_anchor(&contents, anchor.as_deref());
    install_contents_click(&document, &article, &source, &rendered_button, &raw_button)?;
    install_fragment_navigation(&window, &document, &contents, &follow)?;
    if let Some(anchor) = anchor.as_deref() {
        // The article appears after the fetch, so the first jump is ours.
        scroll_to_anchor(&document, anchor);
        follow.start(anchor);
    }
    follow.watch_images()?;

    set_viewer_state(&document, "ready");
    Ok(())
}

/// Largest response accepted for `llms.txt`: the index limit plus a BOM.
const INDEX_WIRE_BYTES: usize = MAX_INDEX_BYTES + 3;

// The index is always the smaller response; both share the same fetch path.
const _: () = assert!(INDEX_WIRE_BYTES < MAX_WIRE_BYTES);

async fn fetch_document(
    window: &Window,
    document_url: &str,
    text: &'static Strings,
) -> Result<Vec<u8>, String> {
    fetch_bytes(
        window,
        document_url,
        "text/markdown, text/plain;q=0.9",
        MAX_WIRE_BYTES,
        text,
    )
    .await
}

async fn fetch_index(
    window: &Window,
    index_url: &str,
    text: &'static Strings,
) -> Result<Vec<u8>, String> {
    fetch_bytes(window, index_url, "text/plain", INDEX_WIRE_BYTES, text).await
}

/// Fetches `url` with the shared timeout, redirect and size policy.
///
/// `wire_limit` is the largest response body accepted, including a BOM. The
/// document limit is larger than the index limit, so both use this one path.
async fn fetch_bytes(
    window: &Window,
    document_url: &str,
    accept: &str,
    wire_limit: usize,
    text: &'static Strings,
) -> Result<Vec<u8>, String> {
    let controller = AbortController::new().map_err(|_| text.init_failed.to_string())?;

    let init = RequestInit::new();
    init.set_method("GET");
    init.set_cache(RequestCache::NoCache);
    init.set_redirect(RequestRedirect::Error);
    let signal = controller.signal();
    init.set_signal(Some(&signal));

    let headers = Headers::new().map_err(|_| text.init_failed.to_string())?;
    headers
        .set("Accept", accept)
        .map_err(|_| text.init_failed.to_string())?;
    init.set_headers(&headers);

    let request = Request::new_with_str_and_init(document_url, &init)
        .map_err(|_| text.request_create_failed.to_string())?;

    let timeout_controller = controller.clone();
    let timeout = Closure::<dyn FnMut()>::new(move || timeout_controller.abort());
    let handle = window
        .set_timeout_with_callback_and_timeout_and_arguments_0(
            timeout.as_ref().unchecked_ref(),
            FETCH_TIMEOUT_MS,
        )
        .map_err(|_| text.init_failed.to_string())?;

    let result = load_response(window, &request, &controller, wire_limit, text).await;
    window.clear_timeout_with_handle(handle);
    drop(timeout);
    result
}

async fn load_response(
    window: &Window,
    request: &Request,
    controller: &AbortController,
    wire_limit: usize,
    text: &'static Strings,
) -> Result<Vec<u8>, String> {
    let response = JsFuture::from(window.fetch_with_request(request))
        .await
        .map_err(|_| {
            if controller.signal().aborted() {
                text.fetch_timeout.to_string()
            } else {
                text.fetch_failed.to_string()
            }
        })?;
    let response: Response = response
        .dyn_into()
        .map_err(|_| text.unexpected_response.to_string())?;

    if !response.ok() {
        return Err(text.http_status(response.status()));
    }

    if declared_length_exceeds(&response.headers(), wire_limit) {
        return Err(size_error(text));
    }

    let body = response
        .body()
        .ok_or_else(|| text.body_missing.to_string())?;
    let reader: ReadableStreamDefaultReader = body
        .get_reader()
        .dyn_into()
        .map_err(|_| text.read_failed.to_string())?;

    let mut bytes: Vec<u8> = Vec::new();
    loop {
        let chunk = JsFuture::from(reader.read())
            .await
            .map_err(|_| text.read_failed.to_string())?;
        if read_result_done(&chunk) {
            break;
        }
        let value = js_sys::Reflect::get(&chunk, &JsValue::from_str("value"))
            .map_err(|_| text.read_failed.to_string())?;
        let chunk_bytes = value
            .dyn_into::<js_sys::Uint8Array>()
            .map_err(|_| text.read_failed.to_string())?;
        let len = chunk_bytes.length() as usize;
        if chunk_exceeds_limit(bytes.len(), len, wire_limit) {
            let _ = reader.cancel();
            return Err(size_error(text));
        }
        let start = bytes.len();
        bytes.resize(start + len, 0);
        chunk_bytes.copy_to(&mut bytes[start..]);
    }

    Ok(bytes)
}

fn declared_length_exceeds(headers: &Headers, wire_limit: usize) -> bool {
    // Fetch delivers decoded bytes, but Content-Length counts encoded bytes.
    if headers.has("content-encoding").unwrap_or(true) {
        return false;
    }
    match headers.get("content-length") {
        Ok(Some(value)) => declared_length_limit_exceeded(Some(&value), wire_limit),
        _ => false,
    }
}

fn declared_length_limit_exceeded(header: Option<&str>, wire_limit: usize) -> bool {
    header
        .and_then(|value| value.trim().parse::<u64>().ok())
        .is_some_and(|value| value > wire_limit as u64)
}

fn chunk_exceeds_limit(received: usize, incoming: usize, wire_limit: usize) -> bool {
    incoming > wire_limit - received
}

fn read_result_done(chunk: &JsValue) -> bool {
    js_sys::Reflect::get(chunk, &JsValue::from_str("done"))
        .ok()
        .and_then(|value| value.as_bool())
        .unwrap_or(false)
}

fn size_error(text: &Strings) -> String {
    text.size_limit()
}

/// Fetches `llms.txt` beside the document and fills the shell's `#documents`.
///
/// The task runs next to the document request, so the article never waits for
/// the index: a missing, slow, oversized or malformed index only leaves the
/// list hidden. Nothing but `llms.txt` is requested here.
fn start_document_nav(
    window: &Window,
    document: &Document,
    base: &str,
    current: &DocumentPath,
    text: &'static Strings,
) {
    let window = window.clone();
    let document = document.clone();
    let current = current.clone();
    let index_url = format!("{base}llms.txt");
    wasm_bindgen_futures::spawn_local(async move {
        let Ok(bytes) = fetch_index(&window, &index_url, text).await else {
            return;
        };
        let Ok(entries) = document_index(&bytes) else {
            return;
        };
        if entries.is_empty() {
            return;
        }
        let _ = render_documents(&window, &document, &entries, &current, text);
    });
}

/// Builds the document list inside the shell's `nav`.
///
/// The list is a `details` element, so it can be folded on a phone; it starts
/// open only when the layout is wide enough. Labels are inserted with
/// `textContent`, and only validated `?page=` links are created.
fn render_documents(
    window: &Window,
    document: &Document,
    entries: &[DocumentEntry],
    current: &DocumentPath,
    text: &'static Strings,
) -> Result<(), JsValue> {
    let nav = element(document, "documents")?;
    nav.set_attribute("aria-label", text.documents_title)?;

    let details = create(document, "details");
    if wide_layout(window) {
        details.set_attribute("open", "")?;
    }
    let summary = create(document, "summary");
    summary.set_text_content(Some(text.documents_title));
    append(&details, &summary);

    let list = create(document, "ul");
    for entry in entries {
        let item = create(document, "li");
        let link = create(document, "a");
        link.set_attribute("href", &format!("./?page={}", entry.path.to_url()))?;
        if entry.path == *current {
            link.set_attribute("aria-current", "page")?;
        }
        link.set_text_content(Some(&entry.title));
        append(&item, &link);
        append(&list, &item);
    }
    append(&details, &list);

    nav.set_text_content(Some(""));
    append(&nav, &details);
    nav.remove_attribute("hidden")?;
    Ok(())
}

/// One link in the in-page contents list, kept so it can be marked current.
#[derive(Clone)]
struct TocLink {
    anchor: String,
    element: Element,
}

/// Builds the in-page contents list from the rendered headings.
///
/// Levels 2 and 3 are listed, each pointing at the id the heading itself uses,
/// so following one is a same-document move and never another fetch. A document
/// without such headings leaves `#toc` hidden. The list is a `details` element,
/// so a phone can fold it the same way as the document list.
fn render_contents(
    window: &Window,
    document: &Document,
    nodes: &[Node],
    text: &'static Strings,
) -> Result<Vec<TocLink>, JsValue> {
    let nav = element(document, "toc")?;
    let entries = table_of_contents(nodes);
    if entries.is_empty() {
        return Ok(Vec::new());
    }
    nav.set_attribute("aria-label", text.toc_title)?;

    let details = create(document, "details");
    if wide_layout(window) {
        details.set_attribute("open", "")?;
    }
    let summary = create(document, "summary");
    summary.set_text_content(Some(text.toc_title));
    append(&details, &summary);

    let list = create(document, "ol");
    let mut links = Vec::with_capacity(entries.len());
    for entry in &entries {
        let item = create(document, "li");
        let _ = item.set_attribute("class", &format!("toc-level-{}", entry.level));
        let link = create(document, "a");
        link.set_attribute("href", &format!("#{}", entry.anchor))?;
        link.set_text_content(Some(&entry.label));
        append(&item, &link);
        append(&list, &item);
        links.push(TocLink {
            anchor: entry.anchor.clone(),
            element: link,
        });
    }
    append(&details, &list);

    nav.set_text_content(Some(""));
    append(&nav, &details);
    nav.remove_attribute("hidden")?;
    Ok(links)
}

/// The heading fragment in the current URL, if it names a generated id.
///
/// Ids are ASCII, so the browser reports the fragment unchanged and nothing is
/// decoded here. A hand-typed or percent-encoded fragment that is not a
/// generated id is ignored: a stray fragment must not fail the page.
fn requested_anchor(window: &Window) -> Option<String> {
    let hash = window.location().hash().ok()?;
    let raw = hash.strip_prefix('#')?;
    is_anchor_id(raw).then(|| raw.to_string())
}

/// Marks the contents entry for the heading the reader is on.
fn set_active_anchor(links: &[TocLink], anchor: Option<&str>) {
    for link in links {
        if anchor == Some(link.anchor.as_str()) {
            let _ = link.element.set_attribute("aria-current", "location");
        } else {
            let _ = link.element.remove_attribute("aria-current");
        }
    }
}

/// Moves to a heading.
///
/// The browser scrolls to a fragment while it parses the HTML, but the article
/// is filled in after the fetch, so the jump to a link that is already visible
/// (or restored from history) is repeated here.
fn scroll_to_anchor(document: &Document, anchor: &str) {
    if let Some(target) = document.get_element_by_id(anchor) {
        target.scroll_into_view();
    }
}

/// Tolerance in CSS pixels for a scroll movement that the viewer did not make.
///
/// Layout rounding can shift the page by a fraction of a pixel when an image
/// settles; a reader moving the page moves it further than this.
const SCROLL_TOLERANCE: f64 = 2.0;

/// Tolerance in CSS pixels for the target's own position in the document.
const LAYOUT_TOLERANCE: f64 = 1.0;

/// How close to the top of the viewport counts as the heading being placed.
///
/// The viewer puts the heading one `scroll-margin-top` (16px) from the top, and
/// the browser's own jump to a fragment may land at either offset.
const ALIGNED_TOP: f64 = 32.0;

/// Keeps a shared heading in view while the layout settles.
///
/// An image has no height until its bytes arrive, so an image above the heading
/// can move it after the first jump. The article is never held back for images:
/// it is drawn at once, and the jump is repeated whenever an image settles the
/// layout. Following stops as soon as the reader moves the page, shows the
/// source, or opens another heading, because a page that pulls itself back is
/// worse than one that is a little off. Nothing here fetches the Markdown again.
#[derive(Clone)]
struct AnchorFollow {
    state: Rc<RefCell<FollowState>>,
}

struct FollowState {
    window: Window,
    document: Document,
    article: Element,
    /// The heading the viewer is holding, while it still owns the position.
    anchor: Option<String>,
    /// Where the target sat in the document at the last correction.
    recorded_top: f64,
    /// The scroll position the viewer last set or accepted.
    expected_y: f64,
    /// Whether the viewer may still correct the position.
    armed: bool,
}

impl AnchorFollow {
    fn new(window: &Window, document: &Document, article: &Element) -> Self {
        Self {
            state: Rc::new(RefCell::new(FollowState {
                window: window.clone(),
                document: document.clone(),
                article: article.clone(),
                anchor: None,
                recorded_top: 0.0,
                expected_y: window.scroll_y().unwrap_or(0.0),
                armed: false,
            })),
        }
    }

    /// Takes over the position after a jump to `anchor`.
    fn start(&self, anchor: &str) {
        let mut state = self.state.borrow_mut();
        state.anchor = Some(anchor.to_string());
        state.armed = true;
        state.remember();
    }

    /// Lets go of the position: the reader moved, chose the source view, or
    /// went to a URL without a heading.
    fn stop(&self) {
        let mut state = self.state.borrow_mut();
        state.anchor = None;
        state.armed = false;
    }

    /// Repeats the last jump after an image settles the layout.
    ///
    /// A failed image counts as well: it keeps its slot, and the article has to
    /// stay readable and in place either way.
    fn correct(&self) {
        let mut state = self.state.borrow_mut();
        if state.armed {
            state.realign();
        }
    }

    /// Watches every image in the article for a settled layout.
    fn watch_images(&self) -> Result<(), JsValue> {
        let article = self.state.borrow().article.clone();
        let images = article.query_selector_all("img")?;
        for index in 0..images.length() {
            let Some(node) = images.item(index) else {
                continue;
            };
            let image = node.unchecked_into::<Element>();
            for event in ["load", "error"] {
                let follow = self.clone();
                let handler = Closure::<dyn FnMut()>::new(move || follow.correct());
                image.add_event_listener_with_callback(event, handler.as_ref().unchecked_ref())?;
                handler.forget();
            }
            // A cached image can settle before this listener exists.
            if image
                .dyn_ref::<web_sys::HtmlImageElement>()
                .is_some_and(|image| image.complete())
            {
                self.correct();
            }
        }
        Ok(())
    }

    /// Stops following when the reader takes the scroll position.
    ///
    /// Wheel, touch and the scroll keys are the reader's own moves and arrive
    /// before the page scrolls, so a slow image cannot pull the view back from
    /// under them. The listeners are passive: they never delay or cancel a
    /// scroll. A scroll from anywhere else, such as a script or the scrollbar,
    /// is caught by watching the target's own position in the document.
    fn watch_reader(&self) -> Result<(), JsValue> {
        let window = self.state.borrow().window.clone();
        for event in ["wheel", "touchstart", "touchmove"] {
            let follow = self.clone();
            let handler = Closure::<dyn FnMut()>::new(move || follow.stop());
            window.add_event_listener_with_callback_and_add_event_listener_options(
                event,
                handler.as_ref().unchecked_ref(),
                &passive_listener(),
            )?;
            handler.forget();
        }
        let follow = self.clone();
        let keys = Closure::<dyn FnMut(web_sys::KeyboardEvent)>::new(move |event| {
            if scroll_key(&event) {
                follow.stop();
            }
        });
        window.add_event_listener_with_callback("keydown", keys.as_ref().unchecked_ref())?;
        keys.forget();
        let follow = self.clone();
        let scroll = Closure::<dyn FnMut()>::new(move || follow.notice_scroll());
        window.add_event_listener_with_callback_and_add_event_listener_options(
            "scroll",
            scroll.as_ref().unchecked_ref(),
            &passive_listener(),
        )?;
        scroll.forget();
        Ok(())
    }

    /// Notices a scroll that the viewer did not make.
    fn notice_scroll(&self) {
        let mut state = self.state.borrow_mut();
        let actual = state.window.scroll_y().unwrap_or(state.expected_y);
        let action = scroll_action(
            state.armed,
            state.expected_y,
            actual,
            Some(state.recorded_top),
            state.target_top(),
            state.target_viewport_top(),
        );
        match action {
            ScrollAction::Ignore => {}
            // The page placed the heading itself, so the record follows it.
            ScrollAction::Accept => state.remember(),
            // An image above the target settled, so this scroll is ours to fix.
            ScrollAction::Realign => state.realign(),
            // The reader moved the page, so the viewer must not move it back.
            ScrollAction::Release => {
                state.anchor = None;
                state.armed = false;
            }
        }
    }
}

impl FollowState {
    /// The element of the heading being held, if it is still in the article.
    fn target(&self) -> Option<Element> {
        let anchor = self.anchor.as_deref()?;
        self.document.get_element_by_id(anchor)
    }

    /// Where the target sits in the document, independent of the scroll.
    fn target_top(&self) -> Option<f64> {
        let target = self.target()?;
        let top = target.get_bounding_client_rect().top();
        Some(top + self.window.scroll_y().unwrap_or(0.0))
    }

    /// Where the target sits on the screen, which the reader does move.
    fn target_viewport_top(&self) -> Option<f64> {
        Some(self.target()?.get_bounding_client_rect().top())
    }

    /// Records the position the viewer owns: where it put the page and where
    /// the target now sits.
    fn remember(&mut self) {
        self.expected_y = self.window.scroll_y().unwrap_or(self.expected_y);
        if let Some(top) = self.target_top() {
            self.recorded_top = top;
        }
    }

    /// Moves back to the target and records the settled position.
    fn realign(&mut self) {
        let Some(anchor) = self.anchor.clone() else {
            return;
        };
        scroll_to_anchor(&self.document, &anchor);
        self.remember();
    }
}

/// What the viewer does after a scroll it did not start.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum ScrollAction {
    /// Nothing: the viewer's own move, or a rounding difference.
    Ignore,
    /// The page put the heading at the top itself, so the record follows it.
    Accept,
    /// An image settled above the target, so the jump is repeated.
    Realign,
    /// The reader moved the page, so the viewer lets go.
    Release,
}

/// Decides whose scroll this is: the viewer's, the layout's, or the reader's.
///
/// The scroll position alone cannot tell a settling image from a reader, so the
/// target's own position in the document is compared as well. Scrolling does not
/// change it; an image above the target does. A scroll that leaves the heading
/// at the top of the viewport is the browser placing it, not a reader leaving
/// it, so the viewer keeps following instead of giving up.
fn scroll_action(
    armed: bool,
    expected_y: f64,
    actual_y: f64,
    recorded_top: Option<f64>,
    current_top: Option<f64>,
    viewport_top: Option<f64>,
) -> ScrollAction {
    if !armed || !scroll_moved(expected_y, actual_y) {
        return ScrollAction::Ignore;
    }
    if target_moved(recorded_top, current_top) {
        return ScrollAction::Realign;
    }
    if viewport_top.is_some_and(|top| (-LAYOUT_TOLERANCE..=ALIGNED_TOP).contains(&top)) {
        return ScrollAction::Accept;
    }
    ScrollAction::Release
}

/// Whether a change in scroll position is larger than layout rounding.
fn scroll_moved(expected_y: f64, actual_y: f64) -> bool {
    (actual_y - expected_y).abs() > SCROLL_TOLERANCE
}

/// Whether the target itself moved inside the document.
///
/// Only a change here means the layout settled under a fixed scroll position.
/// A missing target cannot be corrected, so it is never reported as a layout
/// change and the reader keeps the page.
fn target_moved(recorded: Option<f64>, current: Option<f64>) -> bool {
    match (recorded, current) {
        (Some(recorded), Some(current)) => (current - recorded).abs() > LAYOUT_TOLERANCE,
        _ => false,
    }
}

/// Options that keep a listener from delaying a scroll.
fn passive_listener() -> web_sys::AddEventListenerOptions {
    let options = web_sys::AddEventListenerOptions::new();
    options.set_passive(true);
    options
}

/// Whether a key press scrolls the page.
///
/// Space and the arrow keys also edit a form field, so keys aimed at a field are
/// ignored. A false positive only stops the viewer from correcting, which is the
/// safe direction.
fn scroll_key(event: &web_sys::KeyboardEvent) -> bool {
    let in_field = event
        .target()
        .and_then(|target| target.dyn_into::<Element>().ok())
        .is_some_and(|target| {
            matches!(target.tag_name().as_str(), "INPUT" | "TEXTAREA" | "SELECT")
        });
    if in_field {
        return false;
    }
    matches!(
        event.key().as_str(),
        "ArrowUp"
            | "ArrowDown"
            | "ArrowLeft"
            | "ArrowRight"
            | "PageUp"
            | "PageDown"
            | "Home"
            | "End"
            | " "
            | "Spacebar"
    )
}

/// Keeps the contents list in step with same-document moves.
///
/// Heading links are plain `#id` links, so the browser keeps history, back and
/// forward and keyboard activation without help; this handler only refreshes
/// the current entry and repeats the jump.
fn install_fragment_navigation(
    window: &Window,
    document: &Document,
    links: &[TocLink],
    follow: &AnchorFollow,
) -> Result<(), JsValue> {
    let location = window.clone();
    let article = document.clone();
    let links = links.to_vec();
    let follow = follow.clone();
    let handler = Closure::<dyn FnMut()>::new(move || {
        let anchor = requested_anchor(&location);
        set_active_anchor(&links, anchor.as_deref());
        match anchor {
            Some(anchor) => {
                scroll_to_anchor(&article, &anchor);
                follow.start(&anchor);
            }
            // A URL without a heading leaves the page to the reader.
            None => follow.stop(),
        }
    });
    window.add_event_listener_with_callback("hashchange", handler.as_ref().unchecked_ref())?;
    handler.forget();
    Ok(())
}

/// Returns to the rendered view when a contents link is chosen.
///
/// A heading jump while the Markdown source is shown would move inside a hidden
/// article, so choosing a contents entry always shows the rendered document.
fn install_contents_click(
    document: &Document,
    article: &Element,
    source: &Element,
    rendered_button: &Element,
    raw_button: &Element,
) -> Result<(), JsValue> {
    let nav = element(document, "toc")?;
    let view = View::new(article, source, rendered_button, raw_button);
    let handler = Closure::<dyn FnMut(web_sys::Event)>::new(move |event: web_sys::Event| {
        let Some(link) = clicked_link(&event) else {
            return;
        };
        if link
            .get_attribute("href")
            .is_some_and(|href| href.starts_with('#'))
        {
            view.set_raw(false);
        }
    });
    nav.add_event_listener_with_callback("click", handler.as_ref().unchecked_ref())?;
    handler.forget();
    Ok(())
}

/// The nearest link around the clicked element, if there is one.
fn clicked_link(event: &web_sys::Event) -> Option<Element> {
    let target = event.target()?.dyn_into::<Element>().ok()?;
    target.closest("a").ok().flatten()
}

/// Whether the layout has room for an open document list.
///
/// The query matches the `max-width: 600px` breakpoint in `style.css`. Without
/// a media query API the list stays open, which keeps it usable on wide
/// screens and still collapsible everywhere.
fn wide_layout(window: &Window) -> bool {
    match window.match_media("(min-width: 601px)") {
        Ok(Some(query)) => query.matches(),
        _ => true,
    }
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
    follow: &AnchorFollow,
) {
    let rendered_view = View::new(article, source, rendered_button, raw_button);
    let rendered_handler = Closure::<dyn FnMut()>::new(move || rendered_view.set_raw(false));
    let _ = rendered_button
        .add_event_listener_with_callback("click", rendered_handler.as_ref().unchecked_ref());
    // The page owns these handlers for its lifetime; forgetting avoids
    // complicated drop order between JS and Rust.
    rendered_handler.forget();

    let raw_view = View::new(article, source, rendered_button, raw_button);
    let raw_follow = follow.clone();
    // The source view has no headings, so its position belongs to the reader.
    let raw_handler = Closure::<dyn FnMut()>::new(move || {
        raw_follow.stop();
        raw_view.set_raw(true);
    });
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

fn render_nodes(document: &Document, parent: &Element, nodes: &[Node], text: &'static Strings) {
    for node in nodes {
        render_node(document, parent, node, text);
    }
}

fn render_node(document: &Document, parent: &Element, node: &Node, text: &'static Strings) {
    match node {
        Node::Heading {
            level,
            id,
            children,
        } => {
            let element = create(document, &format!("h{level}"));
            let _ = element.set_attribute("id", id);
            render_nodes(document, &element, children, text);
            // The marker is a same-document link, so the shared URL for this
            // heading is the one already in the address bar.
            let anchor = create(document, "a");
            let _ = anchor.set_attribute("class", "heading-anchor");
            let _ = anchor.set_attribute("href", &format!("#{id}"));
            let _ = anchor.set_attribute("aria-label", text.heading_link);
            anchor.set_text_content(Some("#"));
            append(&element, &anchor);
            append(parent, &element);
        }
        Node::Paragraph(children) => {
            let element = create(document, "p");
            render_nodes(document, &element, children, text);
            append(parent, &element);
        }
        Node::BlockQuote(children) => {
            let element = create(document, "blockquote");
            render_nodes(document, &element, children, text);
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
                render_nodes(document, &li, item, text);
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
                render_rows(document, &thead, head, alignments, "th", text);
                append(&table, &thead);
            }
            if !rows.is_empty() {
                let tbody = create(document, "tbody");
                render_rows(document, &tbody, rows, alignments, "td", text);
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
            render_nodes(document, &element, children, text);
            append(parent, &element);
        }
        Node::Strong(children) => {
            let element = create(document, "strong");
            render_nodes(document, &element, children, text);
            append(parent, &element);
        }
        Node::Strikethrough(children) => {
            let element = create(document, "del");
            render_nodes(document, &element, children, text);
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
            render_nodes(document, &element, children, text);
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
    text: &'static Strings,
) {
    for row in rows {
        let tr = create(document, "tr");
        for (index, cell) in row.iter().enumerate() {
            let cell_element = create(document, cell_tag);
            if let Some(alignment) = alignments.get(index) {
                apply_alignment(&cell_element, alignment);
            }
            render_nodes(document, &cell_element, cell, text);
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
        Node::Heading {
            level: 1, children, ..
        } => {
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
        for limit in [MAX_WIRE_BYTES, INDEX_WIRE_BYTES] {
            assert!(!declared_length_limit_exceeded(None, limit));
            assert!(!declared_length_limit_exceeded(Some(""), limit));
            assert!(!declared_length_limit_exceeded(Some("not a number"), limit));
            assert!(!declared_length_limit_exceeded(
                Some(&limit.to_string()),
                limit
            ));
            assert!(declared_length_limit_exceeded(
                Some(&(limit + 1).to_string()),
                limit
            ));
        }
    }

    #[test]
    fn stream_limit_boundaries() {
        for limit in [MAX_WIRE_BYTES, INDEX_WIRE_BYTES] {
            assert!(!chunk_exceeds_limit(1, limit - 1, limit));
            assert!(chunk_exceeds_limit(1, limit, limit));
            assert!(chunk_exceeds_limit(1, usize::MAX, limit));
        }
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
    fn follow_ignores_layout_rounding() {
        // A fraction of a pixel is layout rounding, not a reader scrolling.
        assert!(!scroll_moved(100.0, 100.0));
        assert!(!scroll_moved(100.0, 101.9));
        assert!(!scroll_moved(100.0, 98.1));
        assert!(scroll_moved(100.0, 102.5));
        assert!(scroll_moved(100.0, 40.0));
        // The viewer's own correction is not a reader moving the page, and an
        // unreleased page is never corrected again.
        assert_eq!(
            scroll_action(true, 100.0, 100.0, Some(10.0), Some(10.0), Some(10.0)),
            ScrollAction::Ignore
        );
        assert_eq!(
            scroll_action(true, 100.0, 100.4, Some(10.0), Some(241.0), Some(0.0)),
            ScrollAction::Ignore
        );
        assert_eq!(
            scroll_action(false, 100.0, 40.0, Some(10.0), Some(10.0), Some(700.0)),
            ScrollAction::Ignore
        );
    }

    #[test]
    fn follow_corrects_only_a_settled_layout() {
        // The image above the heading gained its height: the viewer owns this.
        assert!(target_moved(Some(1506.7), Some(1737.7)));
        assert!(target_moved(Some(1737.7), Some(1506.7)));
        assert!(!target_moved(Some(1506.7), Some(1507.0)));
        assert!(!target_moved(Some(1506.7), Some(1506.7)));
        // Without a target there is nothing to correct, so the reader keeps it.
        assert!(!target_moved(None, Some(1.0)));
        assert!(!target_moved(Some(1.0), None));
        assert!(!target_moved(None, None));
        assert_eq!(
            scroll_action(
                true,
                1076.0,
                1307.0,
                Some(1506.7),
                Some(1737.7),
                Some(430.7)
            ),
            ScrollAction::Realign
        );
        // The reader scrolled with a script or the scrollbar: no correction.
        assert_eq!(
            scroll_action(true, 1076.0, 0.0, Some(1506.7), Some(1506.7), Some(1506.7)),
            ScrollAction::Release
        );
        assert_eq!(
            scroll_action(true, 1307.0, 100.0, None, None, None),
            ScrollAction::Release
        );
        // The browser put the heading at the top itself: the viewer follows it
        // instead of treating its own fragment jump as a reader.
        assert_eq!(
            scroll_action(
                true,
                1075.0,
                1091.0,
                Some(1506.7),
                Some(1506.7),
                Some(415.7)
            ),
            ScrollAction::Release
        );
        assert_eq!(
            scroll_action(true, 1075.0, 1091.0, Some(1506.7), Some(1506.7), Some(16.0)),
            ScrollAction::Accept
        );
        assert_eq!(
            scroll_action(true, 1075.0, 1091.0, Some(1506.7), Some(1506.7), Some(0.0)),
            ScrollAction::Accept
        );
        assert_eq!(
            scroll_action(true, 1075.0, 1091.0, Some(1506.7), Some(1506.7), Some(32.5)),
            ScrollAction::Release
        );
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
