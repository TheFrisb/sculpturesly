import { NodeSelection, Selection, TextSelection } from "@tiptap/pm/state";
import { count } from "./dom.js";

const PARTS = new Set(["comparison", "pictures", "pieceRow", "gap"]);
const NAMES = {
  paragraph: "Text",
  bulletList: "List",
  orderedList: "List",
  smallPrint: "Small print",
  comparison: "Table",
  pictures: "Pictures",
  pieceRow: "Row of pieces",
  gap: "Open place",
};

export const isPart = (node) => PARTS.has(node?.type.name);

export const isEmptyText = (node) =>
  node?.type.name === "paragraph" && node.content.size === 0;

/** Names a block as the writer knows it. */
export function nameOf(node) {
  if (node.type.name === "heading")
    return node.textContent.trim() || "Section heading";
  return NAMES[node.type.name] ?? "Text";
}

/** Names a part with its own words, for a screen reader. */
export function describePart(node) {
  const { type, attrs } = node;
  let words = attrs.caption || attrs.heading || attrs.text || "";

  if (type.name === "pictures")
    words = count(node.childCount, "1 photo", "{n} photos");
  return `${[nameOf(node), words].filter(Boolean).join(", ")}. Enter opens it.`;
}

/** Returns the position of a block by its number. */
export function positionOf(doc, index) {
  let position = 0;

  for (let at = 0; at < index; at += 1) position += doc.child(at).nodeSize;
  return position;
}

/** Returns the place of the block that holds the selection. */
export function findBlock(selection) {
  const { $from } = selection;

  if ($from.depth) return { position: $from.before(1), index: $from.index(0) };
  return { position: $from.pos, index: $from.index(0) };
}

/** Returns the part that holds the selection, or null. */
export function findPart({ doc, selection }) {
  const { position, index } = findBlock(selection);
  const node = doc.maybeChild(index);

  return isPart(node) ? { node, position, index } : null;
}

/** Returns the photo that holds the selection, or null. */
export function findPhoto({ selection }) {
  const { $from, node } = selection;

  if (node?.type.name === "photo") return { node, position: $from.pos };
  for (let depth = $from.depth; depth > 0; depth -= 1)
    if ($from.node(depth).type.name === "photo")
      return { node: $from.node(depth), position: $from.before(depth) };
  return null;
}

/** Chooses a part or a photo as a whole. */
export function selectNode(view, position, { scroll = false } = {}) {
  const { tr } = view.state;

  tr.setSelection(NodeSelection.create(tr.doc, position)).setMeta(
    "addToHistory",
    false,
  );
  view.dispatch(scroll ? tr.scrollIntoView() : tr);
}

/** Puts the cursor into the text nearest to a position. */
export function putCursor(view, position, { bias = 1, scroll = true } = {}) {
  const { tr } = view.state;
  const place = Math.max(0, Math.min(position, tr.doc.content.size));

  tr.setSelection(TextSelection.near(tr.doc.resolve(place), bias));
  view.dispatch(scroll ? tr.scrollIntoView() : tr);
  view.focus();
}

/** Puts a new block after another and returns its position. */
export function insertPart(view, json, after = null) {
  const { state } = view;
  const { doc, tr, schema } = state;
  const node = schema.nodeFromJSON(json);
  const { position, index } =
    after === null ? findBlock(state.selection) : after;
  const current = doc.maybeChild(index);
  let place = position + (current?.nodeSize ?? 0);

  if (after === null && isEmptyText(current)) {
    place = position;
    tr.replaceWith(position, position + current.nodeSize, node);
  } else tr.insert(place, node);
  tr.setSelection(
    isPart(node)
      ? NodeSelection.create(tr.doc, place)
      : Selection.near(tr.doc.resolve(place + 1)),
  );
  view.dispatch(tr.setMeta("step", "the new part").scrollIntoView());
  return place;
}

/** Takes a block out of the text. */
export function removePart(view, position, { isKey = false } = {}) {
  const { doc, tr } = view.state;
  const node = doc.nodeAt(position);

  tr.delete(position, position + node.nodeSize);
  tr.setSelection(
    TextSelection.near(tr.doc.resolve(Math.min(position, tr.doc.content.size))),
  );
  tr.setMeta("step", `the removal of ${nameOf(node)}`);
  tr.setMeta("removed", { position, name: nameOf(node), isKey });
  view.dispatch(tr);
}

/** Takes a photo out of its part, and the part with the last one. */
export function removePhoto(view, position, { isKey = false } = {}) {
  const { tr } = view.state;
  const $at = tr.doc.resolve(position);
  const part = $at.before(1);
  const { nodeSize, childCount } = $at.node(1);
  const isLast = $at.index() === childCount - 1;

  if (childCount === 1) {
    tr.delete(part, part + nodeSize);
    tr.setSelection(TextSelection.near(tr.doc.resolve(part)));
  } else {
    tr.delete(position, position + $at.nodeAfter.nodeSize);
    const beside = isLast ? position - $at.nodeBefore.nodeSize : position;
    tr.setSelection(NodeSelection.create(tr.doc, beside));
  }
  tr.setMeta("step", "the removal of the photo");
  tr.setMeta("removed", { position: part, name: "Photo", isKey });
  view.dispatch(tr);
}

/** Returns the element that shows a block. */
export function partElement(view, position) {
  const element = view.nodeDOM(position);

  return element instanceof HTMLElement ? element : null;
}

/** Lists what the Tab key reaches inside a part. */
export function listInnerStops(part) {
  return [
    ...part.querySelectorAll(
      "[data-stop], input, textarea, select, button, a[href]",
    ),
  ].filter(
    (element) =>
      element.checkVisibility() &&
      !element.disabled &&
      (element.matches("[data-stop]") || element.tabIndex >= 0) &&
      !element.closest("[data-link]"),
  );
}

/** Goes to the first field of a part. */
export function openPart(view, position) {
  const isPictures = view.state.doc.nodeAt(position).type.name === "pictures";
  const place = isPictures ? position + 1 : position;

  if (isPictures) selectNode(view, place);
  const part = partElement(view, place);
  if (!part) return;
  const inner = listInnerStops(part).filter(
    (element) => !element.closest("[data-head], .w-shot"),
  );

  goInto(view, inner[0] ?? part);
}

/** Scrolls until a part is in view. */
export function showWhole(view, position) {
  requestAnimationFrame(() =>
    partElement(view, position)?.scrollIntoView({
      block: "nearest",
      behavior: "instant",
    }),
  );
}

/** Puts the focus on a field or the cursor into a cell. */
export function goInto(view, element) {
  if (element.matches("[data-stop]")) {
    putCursor(view, view.posAtDOM(element, element.childNodes.length), {
      bias: -1,
    });
    return;
  }
  element.focus();
  if (element.matches("input[type=text], input[type=number], textarea"))
    element.select();
}

/** Gives a chosen part the focus, so that a screen reader reads its name. */
export function focusPart(element) {
  const selection = getSelection();

  if (!selection.rangeCount) selection.collapse(element, 0);
  element.tabIndex = -1;
  element.focus({ preventScroll: true });
  element.addEventListener("blur", () => element.removeAttribute("tabindex"), {
    once: true,
  });
}
