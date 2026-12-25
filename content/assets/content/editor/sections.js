import { TextSelection } from "@tiptap/pm/state";
import { button, h, icon, put, setOff, sign } from "./dom.js";
import {
  canMoveSection,
  keepInPlace,
  listSections,
  moveSection,
} from "./move.js";
import { positionOf } from "./parts.js";

/** Lists the sections, each with its two arrows. */
export function createSections(desk, { onpick } = {}) {
  const list = h("ol", { class: "w-section-list", role: "list" });
  const add = button("Add a section", addSection, {
    class: "w-button is-small is-plain",
  });
  const element = h(
    "nav",
    { class: "w-sections", "aria-label": "Sections", "data-area": "" },
    h("h2", { class: "w-label" }, "Sections"),
    list,
    add,
  );
  let drawn = "";

  add.prepend(icon("plus"));

  function addSection() {
    const { view, state } = desk.editor;
    const { doc, tr, schema } = state;
    const last = doc.lastChild;
    const isFree = last.type.name === "paragraph" && !last.content.size;
    const place = isFree ? doc.content.size - last.nodeSize : doc.content.size;

    tr.insert(place, schema.nodes.heading.create({ level: 2 }));
    tr.setSelection(TextSelection.create(tr.doc, place + 1));
    onpick?.();
    desk.start();
    view.dispatch(tr.setMeta("step", "the new section").scrollIntoView());
    view.focus();
  }

  function go(index) {
    const { view, state } = desk.editor;
    const position = positionOf(state.doc, index);
    const { tr } = state;

    onpick?.();
    desk.start();
    tr.setSelection(
      TextSelection.create(
        state.doc,
        position + state.doc.child(index).nodeSize - 1,
      ),
    );
    view.dispatch(tr);
    view.focus({ preventScroll: true });
    desk.scrollTo(view.nodeDOM(position));
  }

  function move(control, index, step) {
    keepInPlace(control, () => {
      const now = moveSection(desk, index, step);
      if (now === null) return;
      draw();
      const row = list.querySelector(`[data-index="${now}"]`);
      const same = row?.querySelector(`[data-step="${step}"]`);
      same?.focus({ preventScroll: true });
    });
  }

  function draw() {
    const { doc, selection } = desk.editor.state;
    const sections = listSections(doc);
    const here = selection.$from.index(0);
    const current = sections.findLast(({ index }) => index <= here)?.index;
    const key = JSON.stringify([
      sections.map(({ index, level, name }) => [index, level, name]),
      desk.hasStarted ? current : null,
    ]);

    if (key === drawn) return;
    const focused = list.contains(document.activeElement)
      ? describeFocus(document.activeElement)
      : null;
    drawn = key;
    list.replaceChildren(
      ...sections.map(({ index, level, name }) => {
        const words = name || "Section without a heading";
        const up = sign("up", `Move ${words} up`, () => move(up, index, -1), {
          "data-step": "-1",
        });
        const down = sign(
          "down",
          `Move ${words} down`,
          () => move(down, index, 1),
          { "data-step": "1" },
        );
        const go_ = h(
          "button",
          { type: "button", class: "w-section", onclick: () => go(index) },
          words,
        );
        setOff(
          up,
          !canMoveSection(doc, index, -1) && `${words} is already first`,
        );
        setOff(
          down,
          !canMoveSection(doc, index, 1) && `${words} is already last`,
        );
        const isCurrent = desk.hasStarted && index === current;
        put(go_, "aria-current", isCurrent ? "true" : null);
        return h(
          "li",
          { "data-index": index, "data-level": level },
          go_,
          h("span", { class: "w-moves" }, up, down),
        );
      }),
    );
    if (focused) list.querySelector(focused)?.focus({ preventScroll: true });
  }

  function describeFocus(control) {
    const { index } = control.closest("li").dataset;
    const { step } = control.dataset;

    return `[data-index="${index}"] ${step ? `[data-step="${step}"]` : ".w-section"}`;
  }

  element.addEventListener("keydown", (event) => {
    const step = { ArrowUp: -1, ArrowDown: 1 }[event.key];
    const row = event.target.closest("li");
    const isMove = event.shiftKey && (event.altKey || event.ctrlKey);

    if (!step || !row || !isMove) return;
    event.preventDefault();
    event.stopPropagation();
    const index = Number(row.dataset.index);
    const now = moveSection(desk, index, step);
    if (now === null) return;
    draw();
    list
      .querySelector(`[data-index="${now}"] .w-section`)
      ?.focus({ preventScroll: true });
  });

  return { element, draw };
}
