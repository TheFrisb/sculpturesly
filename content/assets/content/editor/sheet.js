import { fill, h, isNarrow, sign } from "./dom.js";
import { showKeys } from "./keys.js";
import { toolButton } from "./views/part.js";

/** Shows the sections and the details in a sheet, where there is no room beside. */
export function createSheet(desk) {
  let sheet = null;

  function openSheet() {
    if (!isNarrow.matches || sheet) return;
    const { sections, details, putBack } = desk.shell;
    const heading = h("h2", { tabindex: "-1" }, "Details");
    const body = h("div", { class: "w-sheet-body" });

    sheet = h(
      "dialog",
      { class: "w-dialog is-details", "aria-label": "Details" },
      h(
        "div",
        { class: "w-dialog-head" },
        heading,
        sign("close", "Close", () => sheet.close()),
      ),
      body,
    );
    fill(
      body,
      sections.element,
      details.element,
      h(
        "div",
        { class: "w-moves w-sheet-foot" },
        toolButton("Redo", () => desk.redo()),
        toolButton("Keys", showKeys),
      ),
    );
    sheet.addEventListener("close", () => {
      putBack();
      sheet.remove();
      sheet = null;
      desk.focusLast();
    });
    document.body.append(sheet);
    sheet.showModal();
    heading.focus();
  }

  const closeSheet = () => sheet?.close();

  isNarrow.addEventListener("change", closeSheet);
  return { openSheet, closeSheet };
}
