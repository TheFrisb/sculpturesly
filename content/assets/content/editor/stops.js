import { NodeSelection } from "@tiptap/pm/state";
import { isDead, listLinks } from "./links.js";
import {
  findPart,
  focusPart,
  goInto,
  isPart,
  listInnerStops,
  partElement,
  putCursor,
  selectNode,
} from "./parts.js";

const LINES = new Set(["photoTitle", "photoLine"]);
const FOCUSABLE =
  "a[href], button, input, select, textarea, summary, iframe, [tabindex]";

const isReachable = (element) =>
  element.tabIndex >= 0 &&
  !element.disabled &&
  element.checkVisibility({ visibilityProperty: true });

function focusBeside(root, direction) {
  const wanted =
    direction > 0
      ? Node.DOCUMENT_POSITION_FOLLOWING
      : Node.DOCUMENT_POSITION_PRECEDING;
  const outside = [...document.querySelectorAll(FOCUSABLE)].filter(
    (element) =>
      !root.contains(element) &&
      !element.contains(root) &&
      root.compareDocumentPosition(element) & wanted &&
      isReachable(element),
  );

  (direction > 0 ? outside[0] : outside.at(-1))?.focus();
}

function listStops(desk) {
  const { doc } = desk.editor.state;
  const stops = [];

  doc.forEach((node, position) => {
    if (isPart(node))
      stops.push({
        from: position,
        to: position + node.nodeSize,
        isPart: true,
      });
  });
  for (const link of listLinks(doc)) {
    const isInPart = stops.some(
      ({ from, to }) => link.from >= from && link.to <= to,
    );
    if (!isInPart && isDead(desk, link.attrs)) stops.push(link);
  }
  return stops.sort((one, other) => one.from - other.from);
}

/** Moves with the Tab key from the cursor to the next part or dead link. */
export function createStops(desk) {
  const step = (from, to, direction) => {
    const { view } = desk.editor;
    const stops = listStops(desk);
    const next =
      direction > 0
        ? stops.find((stop) => stop.from >= to)
        : stops.findLast((stop) => stop.to <= from);

    if (!next) return focusBeside(view.dom, direction);
    if (!next.isPart) return putCursor(view, next.to, { bias: -1 });
    selectNode(view, next.from, { scroll: true });
    const element = partElement(view, next.from);
    if (element) focusPart(element);
    return undefined;
  };

  function press(event) {
    const { view, state } = desk.editor;
    const { target, key, shiftKey } = event;
    const isLine =
      target === view.dom
        ? LINES.has(state.selection.$from.parent.type.name)
        : target.matches("[data-line], .w-line");
    const isEnter = key === "Enter" && isLine;

    if (key === "Escape") return leave(event);
    if ((key !== "Tab" && !isEnter) || event.isComposing) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (desk.links.mention.isOpen() && target === view.dom) return;
    event.preventDefault();
    event.stopPropagation();
    const direction = shiftKey ? -1 : 1;
    const { selection } = state;
    const part = findPart(state);
    const element = part && partElement(view, part.position);

    if (!part) return step(selection.from, selection.to, direction);
    const end = part.position + part.node.nodeSize;
    const isClosed = target === element;
    if (isClosed || (target === view.dom && selection instanceof NodeSelection))
      return step(part.position, end, direction);
    const stops = listInnerStops(element);
    const current =
      target === view.dom
        ? element.contains(view.domAtPos(selection.head).node) &&
          closestStop(view, selection.head)
        : target;
    const next = stops[stops.indexOf(current) + direction];

    if (next) return goInto(view, next);
    if (direction < 0) {
      selectNode(view, part.position, { scroll: true });
      return focusPart(element);
    }
    return step(part.position, end, direction);
  }

  function leave(event) {
    const { view, state } = desk.editor;
    const part = findPart(state);
    if (!part || desk.links.mention.isOpen()) return;
    const element = partElement(view, part.position);
    const isChosen =
      event.target === element ||
      (event.target === view.dom && state.selection.node === part.node);

    if (isChosen) return;
    event.preventDefault();
    event.stopPropagation();
    selectNode(view, part.position);
    if (element) focusPart(element);
  }

  return { press };
}

function closestStop(view, position) {
  const { node } = view.domAtPos(position);
  const element = node.nodeType === 3 ? node.parentElement : node;

  return element.closest("[data-stop]");
}
