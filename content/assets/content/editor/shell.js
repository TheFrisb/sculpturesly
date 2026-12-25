import { createBar } from "./bar.js";
import { createDetails } from "./details.js";
import { h, isWide } from "./dom.js";
import { createOpening } from "./opening.js";
import { putCursor } from "./parts.js";
import { createSections } from "./sections.js";
import { createDock, createTools } from "./toolbar.js";

/** Lays the screen out: the bar, the tools, the story and what stands beside it. */
export function createShell(desk) {
  const bar = createBar(desk);
  const tools = createTools(desk);
  const dock = createDock(desk);
  const sections = createSections(desk, { onpick: () => desk.closeSheet() });
  const details = createDetails(desk);
  const opening = createOpening(desk);
  const { bubble, mention } = desk.links;
  const holder = h("div", { class: "w-text" });
  const surface = h("div", { class: "w-surface" }, holder, bubble.element);
  const page = h(
    "article",
    { class: "j-page w-page" },
    opening.element,
    h("div", { class: "w-grid" }, surface),
  );
  const area = h("div", { class: "w-story", "data-area": "" }, page);
  const left = h("div", { class: "w-left" });
  const right = h("div", { class: "w-right" });
  const skip = h("a", { class: "w-skip", href: "#story-text" }, "To the text");

  function putBack() {
    (isWide.matches ? left : right).append(sections.element);
    right.append(details.element);
  }

  function draw({ isBesideToo = true } = {}) {
    page.className = `j-page w-page t-${desk.topic?.colour ?? "green"}`;
    for (const part of [opening, bar, tools, dock]) part.draw();
    if (isBesideToo) for (const part of [sections, details]) part.draw();
    bubble.update();
    mention.lay();
  }

  skip.addEventListener("click", (event) => {
    const { view, state } = desk.editor;

    event.preventDefault();
    desk.start();
    putCursor(view, state.selection.head);
  });
  isWide.addEventListener("change", putBack);
  putBack();
  return {
    details,
    draw,
    holder,
    area,
    opening,
    page,
    putBack,
    sections,
    surface,
    back: bar.back,
    over: { bar: bar.element, toolbar: tools.element },
    element: [
      skip,
      bar.element,
      desk.notices.element,
      h(
        "div",
        { class: "w-frame" },
        left,
        h(
          "main",
          { class: "w-middle", "aria-labelledby": "w-title" },
          tools.element,
          area,
        ),
        right,
      ),
      h("section", { "aria-label": "Tools" }, dock.element),
      mention.element,
    ],
  };
}
