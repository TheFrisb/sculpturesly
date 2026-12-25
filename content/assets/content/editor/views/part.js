import { button, field, h, setHint, setOff, setValue, sign } from "../dom.js";
import { movePart } from "../move.js";
import {
  focusPart,
  isPart,
  nameOf,
  partElement,
  removePart,
  selectNode,
} from "../parts.js";
import { cut } from "../story.js";

const INTERACTIVE = "input, select, button, textarea, label, a, summary";
const DRAGGED = /^(drag|drop|cut|copy|paste)/;

/** Ties an element to its part of the text and keeps it drawn. */
export function createPart(desk, props, { dom, contentDOM, head, draw }) {
  const { editor, getPos } = props;
  const view = {
    node: props.node,
    getPos,
    set(name, value, step) {
      const { tr } = editor.state;

      tr.setNodeAttribute(getPos(), name, value);
      desk.steps.group(tr, `${name}@${getPos()}`, step);
      editor.view.dispatch(tr);
    },
  };
  const isInside = (target) => contentDOM?.contains(target) ?? false;

  function claim() {
    const { selection } = editor.state;
    const from = getPos();
    const to = from + view.node.nodeSize;

    if (selection.from < from || selection.to > to)
      selectNode(editor.view, from);
  }

  function redraw(decorations) {
    if (decorations)
      view.isCurrent = decorations.some(({ spec }) => spec.isCurrent);
    head?.update(decorations);
    draw(view.node, view);
  }

  dom.dataset.part = view.node.type.name;
  if (!dom.matches("figure")) dom.setAttribute("role", "group");
  dom.addEventListener("focusin", ({ target }) => {
    if (target !== dom && !isInside(target)) claim();
  });
  dom.addEventListener("click", (event) => {
    if (isInside(event.target) || event.target.closest(INTERACTIVE)) return;
    desk.start();
    selectNode(editor.view, getPos());
    if (isPart(props.node)) focusPart(dom);
    else editor.view.focus();
  });
  redraw(props.decorations);
  desk.views.add(redraw);

  return {
    dom,
    contentDOM,
    update(node, decorations) {
      if (node.type !== view.node.type) return false;
      view.node = node;
      redraw(decorations);
      return true;
    },
    stopEvent({ type, target }) {
      if (DRAGGED.test(type) || isInside(target)) return false;
      return target !== dom || !type.startsWith("key");
    },
    ignoreMutation: ({ target }) => !isInside(target),
    destroy: () => desk.views.delete(redraw),
  };
}

/** Draws the line over a part: its name, its arrows and its cross. */
export function createHead(desk, props, extra = []) {
  const { getPos } = props;
  const name = nameOf(props.node);
  const press = (step) => () => pressArrow(desk, dom, getPos(), step);
  const up = sign("up", `Move ${name} up`, press(-1), { "data-move": "-1" });
  const down = sign("down", `Move ${name} down`, press(1), {
    "data-move": "1",
  });
  const remove = sign("close", `Remove ${name}`, () =>
    removePart(props.editor.view, getPos()),
  );
  const dom = h(
    "div",
    {
      class: "w-head w-tool",
      "data-head": "",
      contenteditable: "false",
    },
    h("span", { class: "w-name" }, name),
    h("span", { class: "w-opens", "aria-hidden": "true" }, "Enter opens it"),
    ...extra,
    h("span", { class: "w-moves" }, up, down, remove),
  );

  return {
    dom,
    update(decorations) {
      if (!decorations) return;
      const has = (key) => decorations.some(({ spec }) => spec[key]);
      setOff(up, has("isFirst") && `${name} is already first`);
      setOff(down, has("isLast") && `${name} is already last`);
    },
  };
}

/** Moves a part and keeps the pressed arrow under the pointer. */
export function pressArrow(desk, holder, position, step) {
  const selector = `[data-move="${step}"]`;
  const before = holder.querySelector(selector);
  const { top } = before.getBoundingClientRect();
  const hadFocus = before === document.activeElement;
  const place = movePart(desk, position, step);

  if (place === null) return;
  const next = partElement(desk.editor.view, place)?.querySelector(selector);
  if (!next) return;
  window.scrollBy({
    top: next.getBoundingClientRect().top - top,
    behavior: "instant",
  });
  if (hadFocus) next.focus({ preventScroll: true });
}

/** Makes a field for a text that a part keeps. */
export function createArea(view, label, name, options = {}) {
  const { limit, step, className = "", help, isLine = true, wrap } = options;
  const control = h("textarea", {
    class: "w-area",
    "aria-label": label,
    "data-line": isLine,
    maxlength: limit,
    oninput: () => view().set(name, cut(control.value, limit), step),
  });
  const wrapper = field(label, control, { help, name, wrap });

  wrapper.classList.add("w-tool", ...className.split(" ").filter(Boolean));
  wrapper.contentEditable = "false";
  return {
    control,
    wrapper,
    draw(node, hint = "") {
      setValue(control, node.attrs[name]);
      setHint(control, hint);
      wrapper.classList.toggle("is-empty", !node.attrs[name] && !hint);
    },
  };
}

/** Makes a small button for a part or a group of details. */
export function toolButton(label, run, props = {}) {
  return button(label, run, { class: "w-button is-small", ...props });
}
