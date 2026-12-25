import { h, isTouch, setOff, sign } from "./dom.js";
import { createDrag, movePart, moveSection } from "./move.js";
import { isEmptyText, isPart, nameOf, positionOf } from "./parts.js";

/** Shows the signs beside a block of text to somebody with a mouse. */
export function createGutter(desk, surface) {
  const add = sign("plus", "Add a part here", () =>
    desk.openAdd({ anchor: add, after: index }),
  );
  const grip = sign("grip", "Drag to move", null, { class: "w-sign w-grip" });
  const up = sign("up", "Move up", () => move(-1));
  const down = sign("down", "Move down", () => move(1));
  const element = h(
    "div",
    { class: "w-gutter", hidden: true, "aria-hidden": "true" },
    add,
    h("span", { class: "w-gutter-moves" }, up, grip, down),
  );
  let index = 0;

  for (const control of [add, grip, up, down]) control.tabIndex = -1;
  const drag = createDrag(desk, {
    grip,
    surface,
    readPosition: () => positionOf(desk.editor.state.doc, index),
  });

  const blocks = () => desk.editor.view.dom.children;

  function readIndex(target) {
    const block = [...blocks()].findIndex((child) => child.contains(target));

    return block;
  }

  function show(at) {
    const { doc } = desk.editor.state;
    const element_ = blocks()[at];
    const node = doc.maybeChild(at);

    if (!element_ || !node) return hide();
    index = at;
    const box = surface.getBoundingClientRect();
    const { top } = element_.getBoundingClientRect();
    const line = Number.parseFloat(getComputedStyle(element_).lineHeight) || 32;
    const isInPart = isPart(node);
    element.hidden = false;
    element.classList.toggle("is-part", isInPart);
    element.style.top = `${top - box.top + (isInPart ? 0 : line / 2)}px`;
    up.parentElement.hidden =
      isInPart || (isEmptyText(node) && at === doc.childCount - 1);
    const name = nameOf(node);
    setOff(up, at === 0 && `${name} is already first`);
    setOff(down, at >= doc.childCount - 1 && `${name} is already last`);
    return undefined;
  }

  function hide() {
    if (!drag.isDragging()) element.hidden = true;
  }

  function showAgain() {
    if (!element.hidden && !drag.isDragging())
      show(Math.min(index, blocks().length - 1));
  }

  function move(step) {
    const { doc } = desk.editor.state;
    const node = doc.maybeChild(index);
    const top = element.getBoundingClientRect().top;

    if (!node) return;
    let now = null;
    if (node.type.name === "heading") now = moveSection(desk, index, step);
    else {
      const place = movePart(desk, positionOf(doc, index), step);
      if (place !== null) now = desk.editor.state.doc.resolve(place).index(0);
    }
    if (now === null) return;
    show(now);
    window.scrollBy({
      top: element.getBoundingClientRect().top - top,
      behavior: "instant",
    });
  }

  surface.addEventListener("pointermove", (event) => {
    if (isTouch.matches || event.pointerType !== "mouse" || drag.isDragging())
      return;
    if (element.contains(event.target)) return;
    const at = readIndex(event.target);
    if (at >= 0) show(at);
    else {
      const near = [...blocks()].findIndex((child) => {
        const box = child.getBoundingClientRect();
        return event.clientY >= box.top && event.clientY <= box.bottom;
      });
      if (near >= 0) show(near);
    }
  });
  surface.addEventListener("pointerleave", hide);
  element.addEventListener("pointerdown", (event) => event.preventDefault());
  desk.events.on("doc", showAgain);
  new ResizeObserver(showAgain).observe(surface);

  return { element, hide };
}
