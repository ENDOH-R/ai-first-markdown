import init, { run } from "./ai1stmd.js";

// The shell owns the localized startup text. Cache it before the viewer clears
// the error box so a later failure can restore the same message.
const errorBox = document.querySelector("#error");
const STARTUP_ERROR = errorBox ? errorBox.textContent : "";
const INITIALIZATION_TIMEOUT_MS = 15000;

function showStartupError() {
  document.documentElement.dataset.viewer = "ready";
  const article = document.querySelector("#document");
  if (article) article.textContent = "";
  const box = document.querySelector("#error");
  if (box) {
    box.hidden = false;
    box.textContent = STARTUP_ERROR;
  }
}

async function main() {
  // The fallback timer handles a script that never loads. Once this module
  // starts, enforce a finite deadline for WASM initialization as well.
  document.documentElement.dataset.viewer = "starting";
  let timedOut = false;
  const deadline = window.setTimeout(() => {
    timedOut = true;
    showStartupError();
  }, INITIALIZATION_TIMEOUT_MS);

  try {
    await init();
  } catch (error) {
    if (!timedOut) {
      window.clearTimeout(deadline);
      showStartupError();
    }
    console.error(error);
    return;
  }

  // A late initialization must not replace the timeout guidance or fetch a
  // document after the failure has been shown.
  if (timedOut) return;
  window.clearTimeout(deadline);

  try {
    await run();
  } catch (error) {
    showStartupError();
    console.error(error);
  }
}

main();
