import { toggleMark } from "@tiptap/pm/commands";
import { liftListItem, wrapRangeInList } from "@tiptap/pm/schema-list";
import { TextSelection } from "@tiptap/pm/state";
import { canJoin, liftTarget } from "@tiptap/pm/transform";
import { isMac } from "./dom.js";
import { findBlock, isPart } from "./parts.js";

const COMMAND = isMac ? "Cmd" : "Ctrl";

export const KINDS = [
  { value: "paragraph", label: "Text" },
  { value: "heading-2", label: "Section heading" },
  { value: "heading-3", label: "Smaller heading" },
  { value: "smallPrint", label: "Small print" },
];

/** Returns the kind of text at the cursor, as the list of kinds names it. */
export function kindOf(state) {
  const { node, $from } = state.selection;
  if (node) return "";
  const { parent } = $from;

  if (parent.type.name === "heading") return `heading-${parent.attrs.level}`;
  if (parent.type.name === "smallPrint") return "smallPrint";
  return $from.depth === 1 && parent.type.name === "paragraph"
    ? "paragraph"
    : "";
}

/** Says whether the block at the cursor can become another kind of text. */
export function canChangeKind(state) {
  const { node, $from } = state.selection;

  return !node && !isPart($from.node(1)) && $from.depth > 0;
}

/** Makes the chosen blocks another kind of text. */
export function setKind(desk, value, step = "the kind of text") {
  const { editor } = desk;
  const [name, level] = value.split("-");
  const attrs = level ? { level: Number(level) } : {};
  const { state, view } = editor;
  const { tr, schema } = state;
  const type = schema.nodes[name];
  const { from, to } = state.selection;

  liftOutOfLists(tr, from, to);
  const start = tr.mapping.map(from);
  const end = tr.mapping.map(to);
  tr.doc.nodesBetween(start, end, (node, position, parent) => {
    if (!node.isTextblock || parent !== tr.doc) return node.type.isTextblock;
    const kept = { ...attrs };
    if (name === "heading" && node.type === type)
      kept.anchor = node.attrs.anchor;
    const at = tr.mapping.slice(0).map(position);
    if (node.type !== type || node.attrs.level !== attrs.level) {
      tr.clearIncompatible(at, type);
      tr.setNodeMarkup(at, type, kept);
    }
    return false;
  });
  if (tr.docChanged) view.dispatch(tr.setMeta("step", step));
  view.focus();
}

function liftOutOfLists(tr, from, to) {
  for (let guard = 0; guard < 8; guard += 1) {
    const $from = tr.doc.resolve(tr.mapping.map(from));
    const $to = tr.doc.resolve(tr.mapping.map(to));
    if ($from.depth < 2 || !/List$/.test($from.node(1).type.name)) return;
    const range = $from.blockRange($to);
    const target = range && liftTarget(range);
    if (target === null || target === undefined) {
      if (!splitOut(tr, $from)) return;
    } else tr.lift(range, target);
  }
}

function splitOut(tr, $from) {
  const list = $from.node(1);
  const position = $from.before(1);
  const lines = [];

  list.descendants((node) => {
    if (node.isTextblock) lines.push(node);
    return !node.isTextblock;
  });
  tr.replaceWith(position, position + list.nodeSize, lines);
  return true;
}

/** Returns the list around the cursor. */
export function findList({ selection: { $from } }) {
  for (let depth = $from.depth; depth > 0; depth -= 1)
    if (/List$/.test($from.node(depth).type.name))
      return { node: $from.node(depth), position: $from.before(depth) };
  return null;
}

/** Makes a list of the chosen blocks, changes its kind or takes it away. */
export function toggleList(desk, name) {
  const { view } = desk.editor;
  const { state } = view;
  const { nodes } = state.schema;
  const type = nodes[name];
  const list = findList(state);
  const send = (tr) => view.dispatch(tr.setMeta("step", "the list"));

  if (list?.node.type === type) {
    if (isInOneItem(state)) liftListItem(nodes.listItem)(state, send);
    else setKind(desk, "paragraph", "the list");
  } else if (list) {
    const { tr } = state;
    tr.setNodeMarkup(list.position, type);
    send(joinLists(tr, list.position));
  } else {
    const { tr } = state;
    const { $from, $to } = state.selection;
    tr.setBlockType($from.pos, $to.pos, nodes.paragraph);
    const range = tr.doc.resolve($from.pos).blockRange(tr.doc.resolve($to.pos));
    if (range && wrapRangeInList(tr, range, type))
      send(joinLists(tr, range.start).scrollIntoView());
  }
  view.focus();
}

const isInOneItem = ({ selection: { $from, $to } }) => $from.sameParent($to);

function joinLists(tr, position) {
  const { type, nodeSize } = tr.doc.nodeAt(position);
  const end = position + nodeSize;

  if (tr.doc.nodeAt(end)?.type === type && canJoin(tr.doc, end)) tr.join(end);
  if (
    tr.doc.resolve(position).nodeBefore?.type === type &&
    canJoin(tr.doc, position)
  )
    tr.join(position);
  return tr;
}

export const switchMark = (type) =>
  toggleMark(type, null, { removeWhenPresent: false });

/** Switches bold or italic for the chosen words. */
export function changeMark(desk, name) {
  const { view, schema } = desk.editor;

  switchMark(schema.marks[name])(view.state, view.dispatch);
  view.focus();
}

/** Says whether all the chosen words carry a mark. */
export function isMarked({ doc, selection, storedMarks }, type) {
  const { $from, from, to, empty } = selection;
  let isWhole = null;

  if (empty) return Boolean(type.isInSet(storedMarks ?? $from.marks()));
  doc.nodesBetween(from, to, ({ isText, marks }) => {
    if (isText) isWhole = isWhole !== false && Boolean(type.isInSet(marks));
  });
  return Boolean(isWhole);
}

/** Returns the sentence at the cursor. */
export function readSentence(view) {
  const { $from } = view.state.selection;

  if (!$from.parent.isTextblock) return "";
  const text = $from.parent.textContent;
  const before = text.slice(0, $from.parentOffset);
  const start =
    Math.max(...[". ", "! ", "? "].map((end) => before.lastIndexOf(end))) + 2;
  const rest = text.slice(start <= 1 ? 0 : start);
  const [sentence = ""] = rest.match(/^.+?[.!?](?=\s|$)|^.+$/) ?? [];

  return sentence.trim();
}

/** Returns the block that holds the cursor. */
export function currentPart(state) {
  const { index, position } = findBlock(state.selection);

  return { index, position, node: state.doc.maybeChild(index) };
}

export const keyOf = (key) => `${COMMAND}+${key}`;

export const isTextSelected = ({ selection }) =>
  selection instanceof TextSelection && !selection.empty;
