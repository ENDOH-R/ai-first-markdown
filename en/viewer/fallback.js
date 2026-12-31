"use strict";

// If the module never starts, replace the blank article with a hint. Once the
// module starts it owns the finite WASM-initialization deadline, so a
// "starting" state must not be treated as a fallback failure here. The viewer
// marks the document as "running" while fetching and "ready" once it has
// rendered or shown its own error; those states must not be overridden.
window.setTimeout(() => {
  const state = document.documentElement.dataset.viewer;
  if (state === "starting" || state === "running" || state === "ready") return;
  document.documentElement.dataset.viewer = "ready";
  const article = document.querySelector("#document");
  if (article) article.textContent = "";
  const box = document.querySelector("#error");
  if (box) {
    box.hidden = false;
    box.textContent =
      "The viewer could not start. Open the Markdown source or the AI index above.";
  }
}, 8000);
