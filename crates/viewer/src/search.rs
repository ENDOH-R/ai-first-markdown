//! Phase 5A: searching the document list built from `llms.txt`.
//!
//! The search is a filter over the entries the Phase 4C list already shows. It
//! never crawls: a document is requested only after the reader types something
//! and only if `llms.txt` names it, and everything it receives stays in memory
//! for this page load.
//!
//! The rules that keep it predictable:
//!
//! - The reader types only after the article is drawn: the open document is
//!   handed to the search, never requested again, and charged to the budget
//!   only when `llms.txt` lists it.
//! - A document is fetched once per page load. Typing again re-reads the cache,
//!   so fast input never restarts a download and never shows an older query's
//!   results: every paint reads the current input. A search with nothing left
//!   to fetch is finished, not still running.
//! - One request is in flight at a time (the design allows up to three), with
//!   the shared timeout, redirect and size policy. Cancelling or clearing the
//!   input aborts that request and discards its answer.
//! - The documents a search may hold are bounded by count and by bytes,
//!   including the open document. Bytes that arrived before a failure or a
//!   cancellation still count, and an over-budget chunk counts in full, so a
//!   retry cannot pass the cap silently. Reaching the cap finishes the search.
//! - Results, labels and snippets are inserted with `textContent`, and a result
//!   links to `./?page=` with the same validated path the list uses.

use ai1stmd_core::{
    decode_markdown, fold_ascii, match_folded, query_needle, DocumentEntry, DocumentIndex,
    DocumentPath, MAX_SEARCH_BYTES, MAX_SEARCH_DOCUMENTS, MAX_WIRE_BYTES,
};
use std::cell::{OnceCell, RefCell};
use std::rc::Rc;
use wasm_bindgen::prelude::*;
use wasm_bindgen::JsCast;
use web_sys::{Document, Element, HtmlInputElement, Window};

use crate::i18n::Strings;
use crate::{append, create, fetch_bytes, FetchControl};

/// The document bodies are Markdown, but a static host may label them as text.
const DOCUMENT_ACCEPT: &str = "text/markdown, text/plain;q=0.9";

/// Bytes still available for another document, or `None` at the cap.
fn remaining_budget(total: usize) -> Option<usize> {
    let remaining = MAX_SEARCH_BYTES.saturating_sub(total);
    (remaining > 0).then_some(remaining)
}

/// The body limit for one document: its own limit or what the budget leaves.
fn document_limit(remaining: usize) -> usize {
    remaining.min(MAX_WIRE_BYTES)
}

/// Whether a size failure came from the search budget, not from the document.
fn budget_stopped(limit: usize, exceeded: bool) -> bool {
    exceeded && limit < MAX_WIRE_BYTES
}

/// Adds received bytes to the running total without overflowing.
fn charge(total: usize, received: usize) -> usize {
    total.saturating_add(received)
}

/// Whether more documents should be fetched for the current input.
///
/// A reached byte cap is terminal: typing again re-reads the cache only, so a
/// stopped search can never fetch past the cap.
fn load_wanted(want: bool, truncated_bytes: bool, pending: bool) -> bool {
    want && !truncated_bytes && pending
}

/// The first document still to fetch.
///
/// The open document is never a candidate: the article fetch owns its body, so
/// a slow article must not make the search request the same file twice.
fn next_pending(docs: &[DocState]) -> Option<usize> {
    docs.iter().position(|doc| matches!(doc, DocState::Pending))
}

/// Marks the open document's slot once its body is known.
///
/// Only a listed document is reused and charged: one the index does not name is
/// never a result, so its bytes must not shrink the budget.
fn place_current(
    current: &DocumentPath,
    entries: &[DocumentEntry],
    docs: &mut [DocState],
    open: &CurrentDoc,
    total: &mut usize,
) {
    let Some(position) = entries.iter().position(|entry| entry.path == *current) else {
        return;
    };
    let Some(slot) = docs.get_mut(position) else {
        return;
    };
    if !matches!(slot, DocState::Article) {
        return;
    }
    match open {
        CurrentDoc::Ready(doc, bytes) => {
            *slot = DocState::Loaded(doc.clone());
            *total = charge(*total, *bytes);
        }
        CurrentDoc::Failed => *slot = DocState::Failed,
        CurrentDoc::Loading => {}
    }
}

/// The `data-state` value: `running` only while a request is in flight or a
/// listed document is still to be fetched, never because results are wanted.
fn view_state(running: bool, waiting: bool, rows: usize) -> &'static str {
    if running || waiting {
        "running"
    } else if rows == 0 {
        "none"
    } else {
        "results"
    }
}

/// The `data-truncated` value: which limits cut the search.
fn truncated_attr(index: bool, bytes: bool) -> &'static str {
    match (index, bytes) {
        (true, true) => "index bytes",
        (true, false) => "index",
        (false, true) => "bytes",
        (false, false) => "none",
    }
}

/// The status line for one view.
///
/// The four cases the reader must be able to tell apart — nothing typed, no
/// match, some documents missing, and a search that was cut short — use their
/// own message, and a cut-short search says which limit it met.
fn status_message(
    text: &'static Strings,
    state: &str,
    rows: usize,
    failed: usize,
    truncated: &str,
) -> String {
    let mut messages: Vec<String> = Vec::new();
    match state {
        "idle" => messages.push(text.search_empty.to_string()),
        "running" => messages.push(text.search_running.to_string()),
        _ if rows == 0 => messages.push(text.search_none.to_string()),
        _ => messages.push(text.search_found(rows)),
    }
    if state != "running" && state != "idle" {
        if truncated.contains("index") {
            messages.push(text.search_truncated_index(MAX_SEARCH_DOCUMENTS));
        }
        if truncated.contains("bytes") {
            messages.push(text.search_truncated_bytes(MAX_SEARCH_BYTES));
        }
        if failed > 0 {
            messages.push(text.search_failed(failed));
        }
    }
    messages.join(" ")
}

/// A document held for searching: its decoded text and, once searched, its
/// ASCII-folded form.
struct Doc {
    text: String,
    /// Filled by the first query, so a body nobody searches is never folded.
    folded: OnceCell<String>,
}

impl Doc {
    fn new(text: String) -> Self {
        Self {
            text,
            folded: OnceCell::new(),
        }
    }

    /// The ASCII-folded body, folded once and reused by later keystrokes.
    fn folded(&self) -> &str {
        self.folded.get_or_init(|| fold_ascii(&self.text))
    }
}

/// What the search knows about one listed document.
#[derive(Clone)]
enum DocState {
    /// Not fetched yet: the reader has not asked for it.
    Pending,
    /// The open document, whose body the article fetch owns. Search must never
    /// request it, so it can only move to `Loaded` or `Failed`.
    Article,
    /// Text available in memory.
    Loaded(Rc<Doc>),
    /// The request failed. It is not repeated during this page load.
    Failed,
}

/// What the search knows about the open document's body.
enum CurrentDoc {
    /// The article is still loading; the search waits for it.
    Loading,
    /// Its body is in memory, with the wire bytes it cost.
    Ready(Rc<Doc>, usize),
    /// The article could not be shown, so it cannot be searched.
    Failed,
}

/// The elements of the search region, created once per page load.
struct Ui {
    root: Element,
    field: HtmlInputElement,
    status: Element,
    list: Element,
}

struct State {
    window: Window,
    document: Document,
    text: &'static Strings,
    base: String,
    current: DocumentPath,
    /// The open document's body, handed over by the article fetch.
    current_doc: CurrentDoc,
    entries: Vec<DocumentEntry>,
    docs: Vec<DocState>,
    /// `llms.txt` held more valid entries than the viewer keeps.
    index_truncated: bool,
    /// Wire bytes received for documents, including the open document's.
    total_bytes: usize,
    /// The newest input, exactly as typed.
    query: String,
    /// Whether results are wanted: set by a non-blank input, cleared by a
    /// cancel or a reached cap. A finished list keeps it set; [`load_wanted`]
    /// decides whether a fetch follows.
    want: bool,
    /// Bumped by a cancel, so an answer for an older input is dropped.
    generation: u32,
    /// A load loop is alive. It may be finishing a cancelled request.
    running: bool,
    /// The request that a cancel must abort.
    active: Option<FetchControl>,
    /// Reading stopped at the byte cap, so it is not resumed.
    truncated_bytes: bool,
    /// The article has settled, so the reader may search.
    ready: bool,
    ui: Option<Ui>,
}

impl State {
    fn has_pending(&self) -> bool {
        next_pending(&self.docs).is_some()
    }

    /// Whether another listed document should be fetched for this input.
    fn wants_load(&self) -> bool {
        load_wanted(self.want, self.truncated_bytes, self.has_pending())
            && query_needle(&self.query).is_some()
    }

    /// Places the open document's body in its listed slot.
    fn place_current(&mut self) {
        place_current(
            &self.current,
            &self.entries,
            &mut self.docs,
            &self.current_doc,
            &mut self.total_bytes,
        );
    }

    /// Stops wanting results and aborts the request in flight.
    fn cancel(&mut self) {
        self.want = false;
        self.generation = self.generation.wrapping_add(1);
        if let Some(control) = self.active.take() {
            control.cancel();
        }
    }
}

/// One row of the results list.
struct Row {
    title: String,
    href: String,
    snippet: Option<String>,
    current: bool,
}

/// What the reader should see for the current input.
struct View {
    /// `idle`, `running`, `none` or `results`.
    state: &'static str,
    failed: usize,
    /// `none`, `index`, `bytes`, or both words together.
    truncated: &'static str,
    rows: Vec<Row>,
}

impl View {
    fn idle() -> Self {
        Self {
            state: "idle",
            failed: 0,
            truncated: "none",
            rows: Vec::new(),
        }
    }
}

/// A document search attached to the shell's `#documents` region.
#[derive(Clone)]
pub(crate) struct Search {
    state: Rc<RefCell<State>>,
}

impl Search {
    pub(crate) fn new(
        window: &Window,
        document: &Document,
        text: &'static Strings,
        base: &str,
        current: &DocumentPath,
    ) -> Self {
        Self {
            state: Rc::new(RefCell::new(State {
                window: window.clone(),
                document: document.clone(),
                text,
                base: base.to_string(),
                current: current.clone(),
                current_doc: CurrentDoc::Loading,
                entries: Vec::new(),
                docs: Vec::new(),
                index_truncated: false,
                total_bytes: 0,
                query: String::new(),
                want: false,
                generation: 0,
                running: false,
                active: None,
                truncated_bytes: false,
                ready: false,
                ui: None,
            })),
        }
    }

    /// Takes the article's Markdown for matching without another request, and
    /// lets the reader type.
    pub(crate) fn set_current_document(&self, markdown: String, bytes: usize) {
        {
            let mut state = self.state.borrow_mut();
            state.current_doc = CurrentDoc::Ready(Rc::new(Doc::new(markdown)), bytes);
            state.ready = true;
            state.place_current();
        }
        self.enable_field();
        self.refresh();
        self.start_if_wanted();
    }

    /// Records that the article failed: the list stays usable without it.
    pub(crate) fn current_document_failed(&self) {
        {
            let mut state = self.state.borrow_mut();
            state.current_doc = CurrentDoc::Failed;
            state.ready = true;
            state.place_current();
        }
        self.enable_field();
        self.refresh();
    }

    /// Takes the validated index entries and builds the search region in `nav`.
    pub(crate) fn attach(&self, nav: &Element, index: &DocumentIndex) -> Result<(), JsValue> {
        {
            let mut state = self.state.borrow_mut();
            if !state.entries.is_empty() {
                return Ok(());
            }
            state.entries = index
                .entries
                .iter()
                .take(MAX_SEARCH_DOCUMENTS)
                .cloned()
                .collect();
            state.index_truncated = index.truncated;
            let current = state.current.clone();
            let docs = state
                .entries
                .iter()
                .map(|entry| {
                    if entry.path == current {
                        DocState::Article
                    } else {
                        DocState::Pending
                    }
                })
                .collect();
            state.docs = docs;
            state.place_current();
        }
        self.mount(nav)?;
        self.refresh();
        Ok(())
    }

    /// Redraws the status line and the results for the current input.
    pub(crate) fn refresh(&self) {
        let view = self.view();
        self.paint(&view);
    }

    fn view(&self) -> View {
        let state = self.state.borrow();
        let Some(needle) = query_needle(&state.query) else {
            return View::idle();
        };
        let mut rows = Vec::new();
        let mut failed = 0;
        for (index, entry) in state.entries.iter().enumerate() {
            let doc = match &state.docs[index] {
                DocState::Loaded(doc) => doc,
                DocState::Failed => {
                    failed += 1;
                    continue;
                }
                // A document that has not arrived yet is not a non-match.
                DocState::Pending | DocState::Article => continue,
            };
            if let Some(found) = match_folded(&needle, &entry.title, &doc.text, doc.folded()) {
                rows.push(Row {
                    title: entry.title.clone(),
                    href: format!("./?page={}", entry.path.to_url()),
                    snippet: found.snippet.map(|snippet| snippet.display()),
                    current: entry.path == state.current,
                });
            }
        }
        let waiting = load_wanted(state.want, state.truncated_bytes, state.has_pending());
        let truncated = truncated_attr(state.index_truncated, state.truncated_bytes);
        let state_attr = view_state(state.running, waiting, rows.len());
        View {
            state: state_attr,
            failed,
            truncated,
            rows,
        }
    }

    fn status_text(&self, view: &View) -> String {
        let text = self.state.borrow().text;
        status_message(
            text,
            view.state,
            view.rows.len(),
            view.failed,
            view.truncated,
        )
    }

    fn paint(&self, view: &View) {
        let state = self.state.borrow();
        let Some(ui) = state.ui.as_ref() else {
            return;
        };
        let document = state.document.clone();
        let _ = ui.root.set_attribute("data-state", view.state);
        let _ = ui
            .root
            .set_attribute("data-failed", &view.failed.to_string());
        let _ = ui.root.set_attribute("data-truncated", view.truncated);
        let status = self.status_text(view);
        ui.status.set_text_content(Some(&status));
        ui.list.set_text_content(Some(""));
        if view.rows.is_empty() {
            let _ = ui.list.set_attribute("hidden", "");
            return;
        }
        let _ = ui.list.remove_attribute("hidden");
        for row in &view.rows {
            let item = create(&document, "li");
            let link = create(&document, "a");
            let _ = link.set_attribute("href", &row.href);
            if row.current {
                let _ = link.set_attribute("aria-current", "page");
            }
            link.set_text_content(Some(&row.title));
            append(&item, &link);
            if let Some(snippet) = &row.snippet {
                let line = create(&document, "p");
                let _ = line.set_attribute("class", "search-snippet");
                line.set_text_content(Some(snippet));
                append(&item, &line);
            }
            append(&ui.list, &item);
        }
    }

    fn mount(&self, nav: &Element) -> Result<(), JsValue> {
        let (input, clear, root) = {
            let mut state = self.state.borrow_mut();
            if state.ui.is_some() {
                return Ok(());
            }
            let document = state.document.clone();
            let text = state.text;

            let root = create(&document, "search");
            root.set_attribute("class", "search")?;
            root.set_attribute("aria-label", text.search_label)?;

            let label = create(&document, "label");
            label.set_attribute("for", "search-input")?;
            label.set_text_content(Some(text.search_label));

            let input = create(&document, "input");
            input.set_attribute("id", "search-input")?;
            input.set_attribute("type", "search")?;
            input.set_attribute("autocomplete", "off")?;
            input.set_attribute("spellcheck", "false")?;
            input.set_attribute("placeholder", text.search_placeholder)?;
            input.set_attribute("aria-controls", "search-results")?;
            input.set_attribute("aria-describedby", "search-status")?;
            if !state.ready {
                // The open document is still loading: searching before its body
                // arrives could request that same file a second time.
                input.set_attribute("disabled", "")?;
            }

            let clear = create(&document, "button");
            clear.set_attribute("id", "search-clear")?;
            clear.set_attribute("type", "button")?;
            clear.set_text_content(Some(text.search_clear));

            let status = create(&document, "p");
            status.set_attribute("id", "search-status")?;
            status.set_attribute("role", "status")?;
            status.set_attribute("aria-live", "polite")?;

            let list = create(&document, "ul");
            list.set_attribute("id", "search-results")?;
            list.set_attribute("aria-label", text.search_results)?;
            list.set_attribute("hidden", "")?;

            append(&root, &label);
            append(&root, &input);
            append(&root, &clear);
            append(&root, &status);
            append(&root, &list);

            let field: HtmlInputElement = input
                .clone()
                .dyn_into()
                .map_err(|_| JsValue::from_str("search input is not an input"))?;
            state.ui = Some(Ui {
                root: root.clone(),
                field,
                status,
                list,
            });
            (input, clear, root)
        };

        let search = self.clone();
        let handler = Closure::<dyn FnMut()>::new(move || search.on_input());
        input.add_event_listener_with_callback("input", handler.as_ref().unchecked_ref())?;
        handler.forget();

        // The field's own clear button fires `search` without an `input` event.
        let search = self.clone();
        let handler = Closure::<dyn FnMut()>::new(move || search.on_input());
        input.add_event_listener_with_callback("search", handler.as_ref().unchecked_ref())?;
        handler.forget();

        let search = self.clone();
        let handler = Closure::<dyn FnMut(web_sys::Event)>::new(move |event: web_sys::Event| {
            event.prevent_default();
            search.on_clear();
        });
        clear.add_event_listener_with_callback("click", handler.as_ref().unchecked_ref())?;
        handler.forget();

        let search = self.clone();
        let handler = Closure::<dyn FnMut(web_sys::KeyboardEvent)>::new(
            move |event: web_sys::KeyboardEvent| {
                if event.key() == "Escape" {
                    search.on_clear();
                }
            },
        );
        input.add_event_listener_with_callback("keydown", handler.as_ref().unchecked_ref())?;
        handler.forget();

        append(nav, &root);
        Ok(())
    }

    fn on_input(&self) {
        let value = {
            let state = self.state.borrow();
            match state.ui.as_ref() {
                Some(ui) => ui.field.value(),
                None => return,
            }
        };
        {
            let mut state = self.state.borrow_mut();
            state.query = value;
            if query_needle(&state.query).is_none() {
                state.cancel();
            } else {
                state.want = true;
            }
        }
        // Always repaint from the newest input: an answer that arrives later
        // paints the same newest input, so a fast typist never sees stale rows.
        self.refresh();
        self.start_if_wanted();
    }

    fn enable_field(&self) {
        if let Some(ui) = self.state.borrow().ui.as_ref() {
            let _ = ui.field.remove_attribute("disabled");
        }
    }

    fn on_clear(&self) {
        {
            let mut state = self.state.borrow_mut();
            if let Some(ui) = state.ui.as_ref() {
                ui.field.set_value("");
                ui.field.focus().ok();
            }
            state.query.clear();
            state.cancel();
        }
        self.refresh();
    }

    fn start_if_wanted(&self) {
        let start = {
            let mut state = self.state.borrow_mut();
            let ready = !state.running && state.ready && state.ui.is_some() && state.wants_load();
            if ready {
                state.running = true;
            }
            ready
        };
        if start {
            let search = self.clone();
            wasm_bindgen_futures::spawn_local(async move {
                search.load().await;
            });
        }
    }

    /// Fetches the listed documents one at a time until the input loses interest.
    async fn load(self) {
        loop {
            let generation = self.state.borrow().generation;
            let Some((index, url, limit)) = self.next_request(generation) else {
                self.finish();
                return;
            };
            let text = self.state.borrow().text;
            let control = match FetchControl::new(text) {
                Ok(control) => control,
                Err(_) => {
                    {
                        let mut state = self.state.borrow_mut();
                        state.docs[index] = DocState::Failed;
                        // Requesting cannot succeed here, so do not retry this
                        // failure for every keystroke.
                        state.want = false;
                    }
                    self.refresh();
                    self.finish();
                    return;
                }
            };
            let window = self.state.borrow().window.clone();
            self.state.borrow_mut().active = Some(control.clone());
            let result = fetch_bytes(&window, &url, DOCUMENT_ACCEPT, limit, text, control).await;
            self.state.borrow_mut().active = None;
            let stop = self.apply(index, result, generation, limit);
            self.refresh();
            if stop {
                self.finish();
                return;
            }
        }
    }

    /// Picks the next document to fetch and the byte budget left for it.
    fn next_request(&self, generation: u32) -> Option<(usize, String, usize)> {
        let mut state = self.state.borrow_mut();
        if state.generation != generation || !state.want {
            return None;
        }
        let index = next_pending(&state.docs)?;
        let Some(remaining) = remaining_budget(state.total_bytes) else {
            // The cap is reached: stop asking for documents and say so.
            state.truncated_bytes = true;
            state.want = false;
            return None;
        };
        let url = format!("{}{}", state.base, state.entries[index].path.to_url());
        Some((index, url, document_limit(remaining)))
    }

    /// Records one answer. Returns whether the whole search must stop.
    fn apply(
        &self,
        index: usize,
        result: Result<Vec<u8>, crate::FetchFailure>,
        generation: u32,
        limit: usize,
    ) -> bool {
        let mut state = self.state.borrow_mut();
        match result {
            Ok(bytes) => {
                state.total_bytes = charge(state.total_bytes, bytes.len());
                if state.generation != generation {
                    // The reader changed or cleared the input: drop this answer
                    // and leave the document pending for the next search.
                    return true;
                }
                match decode_markdown(&bytes) {
                    Ok(markdown) => {
                        state.docs[index] = DocState::Loaded(Rc::new(Doc::new(markdown)));
                    }
                    Err(_) => state.docs[index] = DocState::Failed,
                }
                false
            }
            Err(failure) => {
                // Bytes that arrived before the failure were still received, so
                // they count: a retry must not pass the cap unnoticed.
                state.total_bytes = charge(state.total_bytes, failure.received);
                if state.generation != generation || failure.cancelled {
                    return true;
                }
                if budget_stopped(limit, failure.exceeded) {
                    // The byte cap, not this document, stopped the request: it
                    // stays unsearched, and the status reports the cap instead
                    // of counting it as a failed document.
                    state.truncated_bytes = true;
                    state.want = false;
                    return true;
                }
                state.docs[index] = DocState::Failed;
                false
            }
        }
    }

    fn finish(&self) {
        let restart = {
            let mut state = self.state.borrow_mut();
            state.running = false;
            state.wants_load()
        };
        self.refresh();
        if restart {
            self.start_if_wanted();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::i18n::{EN, JA};

    fn entry(title: &str, path: &str) -> DocumentEntry {
        DocumentEntry {
            title: title.to_string(),
            path: DocumentPath::parse(path).unwrap(),
        }
    }

    #[test]
    fn the_byte_budget_stops_at_the_cap() {
        assert_eq!(remaining_budget(0), Some(MAX_SEARCH_BYTES));
        assert_eq!(remaining_budget(MAX_SEARCH_BYTES - 1), Some(1));
        assert_eq!(remaining_budget(MAX_SEARCH_BYTES), None);
        assert_eq!(remaining_budget(MAX_SEARCH_BYTES + 1), None);
        // A document is limited by its own size unless the budget is smaller.
        assert_eq!(document_limit(MAX_SEARCH_BYTES), MAX_WIRE_BYTES);
        assert_eq!(document_limit(1024), 1024);
        // Bytes that arrived before a failure still count, and never overflow.
        assert_eq!(charge(10, 5), 15);
        assert_eq!(charge(usize::MAX, 5), usize::MAX);
    }

    #[test]
    fn a_finished_search_is_not_reported_as_running() {
        // Every listed document is cached, or the list holds only the open one:
        // the reader still wants results, yet nothing is left to fetch.
        assert_eq!(view_state(false, false, 0), "none");
        assert_eq!(view_state(false, false, 2), "results");
        assert_eq!(view_state(true, false, 2), "running");
        assert_eq!(view_state(false, true, 2), "running");
    }

    #[test]
    fn a_reached_byte_cap_is_never_retried() {
        assert!(load_wanted(true, false, true));
        // The cap is terminal: a new input only re-reads the cache.
        assert!(!load_wanted(true, true, true));
        assert!(!load_wanted(false, false, true));
        assert!(!load_wanted(true, false, false));
    }

    #[test]
    fn an_overflowing_chunk_closes_the_budget() {
        // 1 KiB of budget left: the next body is limited to what remains.
        let total = MAX_SEARCH_BYTES - 1024;
        let limit = document_limit(remaining_budget(total).unwrap());
        assert_eq!(limit, 1024);
        // A chunk that crosses the limit is charged in full, so the cap is
        // reached and a retry cannot fetch another document.
        let charged = charge(total, crate::wire_received(1020, 8));
        assert!(charged >= MAX_SEARCH_BYTES);
        assert_eq!(remaining_budget(charged), None);
    }

    #[test]
    fn the_open_document_is_never_a_fetch_candidate() {
        let docs = [
            DocState::Loaded(Rc::new(Doc::new("cached".to_string()))),
            DocState::Article,
            DocState::Pending,
        ];
        assert_eq!(next_pending(&docs), Some(2));
        assert_eq!(next_pending(&[DocState::Article]), None);
        assert_eq!(next_pending(&[DocState::Failed]), None);
    }

    #[test]
    fn the_open_document_is_folded_only_when_searched() {
        let doc = Doc::new("Guide".to_string());
        assert!(doc.folded.get().is_none());
        assert_eq!(doc.folded(), "guide");
        assert_eq!(doc.folded(), "guide");
        assert!(doc.folded.get().is_some());
    }

    #[test]
    fn the_open_document_is_charged_only_when_listed() {
        let current = DocumentPath::parse("docs/guide.md").unwrap();
        let open = CurrentDoc::Ready(Rc::new(Doc::new("body".to_string())), 10);

        // Not listed: the bytes are never held for a result, so they are free.
        let mut docs = [DocState::Pending];
        let mut total = 0;
        place_current(
            &current,
            &[entry("Home", "index.md")],
            &mut docs,
            &open,
            &mut total,
        );
        assert_eq!(total, 0);
        assert!(matches!(docs[0], DocState::Pending));

        // Listed: the slot is filled once and charged once.
        let entries = [entry("Home", "index.md"), entry("Guide", "docs/guide.md")];
        let mut docs = [DocState::Pending, DocState::Article];
        let mut total = 5;
        place_current(&current, &entries, &mut docs, &open, &mut total);
        assert_eq!(total, 15);
        assert!(matches!(&docs[1], DocState::Loaded(doc) if doc.text == "body"));
        place_current(&current, &entries, &mut docs, &open, &mut total);
        assert_eq!(total, 15, "the open document is charged once");
    }

    #[test]
    fn only_a_budget_sized_limit_counts_as_truncation() {
        assert!(budget_stopped(1024, true));
        assert!(!budget_stopped(MAX_WIRE_BYTES, true));
        assert!(!budget_stopped(1024, false));
    }

    #[test]
    fn the_truncation_attribute_names_each_limit() {
        assert_eq!(truncated_attr(false, false), "none");
        assert_eq!(truncated_attr(true, false), "index");
        assert_eq!(truncated_attr(false, true), "bytes");
        assert_eq!(truncated_attr(true, true), "index bytes");
    }

    #[test]
    fn empty_none_partial_and_truncated_read_differently() {
        let idle = status_message(&JA, "idle", 0, 0, "none");
        let none = status_message(&JA, "none", 0, 0, "none");
        let partial = status_message(&JA, "results", 1, 2, "none");
        let cut = status_message(&JA, "results", 1, 0, "index");
        let bytes = status_message(&JA, "none", 0, 0, "bytes");
        assert_eq!(idle, JA.search_empty);
        assert_eq!(none, JA.search_none);
        assert!(partial.contains(&JA.search_found(1)));
        assert!(partial.contains(&JA.search_failed(2)));
        assert!(cut.contains(&MAX_SEARCH_DOCUMENTS.to_string()));
        assert!(bytes.contains(&MAX_SEARCH_BYTES.to_string()));
        let mut seen = vec![idle, none, partial, cut, bytes];
        seen.sort();
        let before = seen.len();
        seen.dedup();
        assert_eq!(seen.len(), before, "statuses must stay distinct");
    }

    #[test]
    fn a_running_search_says_so_instead_of_none() {
        let running = status_message(&JA, "running", 0, 0, "none");
        assert_eq!(running, JA.search_running);
        assert_ne!(running, JA.search_none);
        // A hit that already arrived is not reported as final while loading.
        assert_eq!(
            status_message(&JA, "running", 1, 0, "index"),
            JA.search_running
        );
    }

    #[test]
    fn english_counts_do_not_read_as_a_broken_plural() {
        let found = status_message(&EN, "results", 1, 0, "none");
        let failed = status_message(&EN, "none", 0, 1, "none");
        assert!(found.contains('1'));
        assert!(failed.contains('1'));
        assert!(!found.contains("1 documents"));
        assert!(!failed.contains("1 documents"));
    }

    #[test]
    fn both_languages_describe_every_status() {
        for text in [&JA, &EN] {
            for state in ["idle", "running", "none", "results"] {
                let message = status_message(text, state, 2, 1, "index bytes");
                assert!(!message.is_empty(), "{state}");
            }
        }
        assert_ne!(
            status_message(&JA, "none", 0, 1, "none"),
            status_message(&EN, "none", 0, 1, "none")
        );
        assert!(status_message(&EN, "results", 3, 0, "none").contains('3'));
        assert!(status_message(&JA, "results", 3, 0, "none").contains('3'));
    }
}
