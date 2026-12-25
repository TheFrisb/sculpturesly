import {
  NodeSelection,
  Plugin,
  PluginKey,
  TextSelection,
} from "@tiptap/pm/state";
import { Decoration, DecorationSet } from "@tiptap/pm/view";
import { button, h, isMac } from "./dom.js";
import { isDead, listLinks } from "./links.js";
import { moveCurrent } from "./move.js";
import {
  describePart,
  findBlock,
  findPart,
  findPhoto,
  focusPart,
  isEmptyText,
  isPart,
  openPart,
  partElement,
  removePart,
  removePhoto,
  selectNode,
} from "./parts.js";

const HINT = "Write, or type @ to link a page, a piece or a story";
const removedKey = new PluginKey("removed");

/** Lets the keyboard reach, open, move and remove the parts between the words. */
export function createBehaviour(desk) {
  const modifier = isMac ? "Ctrl-Shift" : "Alt-Shift";
  const move = (step) => () => {
    moveCurrent(desk, step);
    desk.focusStory();
    return true;
  };
  const step = (direction, side) => (_state, _dispatch, view) =>
    stepToPart(view, direction, side);
  const removeOr = (direction) => (state, dispatch, view) =>
    removeChosen(state, dispatch, view) || chooseBeside(view, direction);

  return {
    keys: {
      [`${modifier}-ArrowUp`]: move(-1),
      [`${modifier}-ArrowDown`]: move(1),
      Enter: openChosen,
      Backspace: removeOr(-1),
      Delete: removeOr(1),
      "Mod-Backspace": removeChosen,
      "Mod-Delete": removeChosen,
      ArrowUp: step(-1, "up"),
      ArrowLeft: step(-1, "backward"),
      ArrowDown: step(1, "down"),
      ArrowRight: step(1, "forward"),
      "Mod-k": () => {
        desk.editLink();
        return true;
      },
      "/": ({ selection: { $from, empty } }) => {
        if (!empty || $from.depth !== 1 || !isEmptyText($from.parent))
          return false;
        desk.openAdd();
        return true;
      },
    },
    plugins: [
      createRemovedPlugin(),
      createMarksPlugin(desk),
      createFocusPlugin(),
    ],
  };
}

function findChosen(state) {
  return state.selection instanceof NodeSelection
    ? (findPhoto(state) ?? findPart(state))
    : null;
}

function openChosen(state, _dispatch, view) {
  const chosen = findChosen(state);

  if (chosen) openPart(view, chosen.position);
  return Boolean(chosen);
}

function removeChosen(state, _dispatch, view) {
  const chosen = findChosen(state);
  if (!chosen) return false;
  const remove = chosen.node.type.name === "photo" ? removePhoto : removePart;

  remove(view, chosen.position, { isKey: true });
  return true;
}

function stepToPart(view, direction, side) {
  const { state } = view;
  const { selection, doc } = state;
  const { index } = findBlock(selection);
  const isOnPart =
    selection instanceof NodeSelection && selection.$from.depth === 0;

  if (isOnPart) return leavePart(view, index, direction);
  if (!(selection instanceof TextSelection) || !selection.empty) return false;
  if (isPart(doc.child(index))) return false;
  if (!isAtEdge(view, direction, side)) return false;
  const beside = doc.maybeChild(index + direction);
  if (!isPart(beside)) return false;
  const { position } = findBlock(selection);
  selectNode(
    view,
    direction < 0
      ? position - beside.nodeSize
      : position + doc.child(index).nodeSize,
    { scroll: true },
  );
  return true;
}

function isAtEdge(view, direction, side) {
  const { selection, doc } = view.state;
  const isWhole = doc.child(findBlock(selection).index).isTextblock;

  return (
    view.endOfTextblock(side) &&
    (isWhole || isEdgeOfBlock(selection.$from, direction))
  );
}

function isEdgeOfBlock($from, direction) {
  for (let depth = $from.depth - 1; depth > 0; depth -= 1) {
    const index = $from.index(depth);
    if (direction < 0 ? index > 0 : index < $from.node(depth).childCount - 1)
      return false;
  }
  return true;
}

function leavePart(view, index, direction) {
  const { doc, tr } = view.state;
  const beside = doc.maybeChild(index + direction);
  const { position } = findBlock(view.state.selection);

  if (isPart(beside)) {
    selectNode(
      view,
      direction < 0
        ? position - beside.nodeSize
        : position + doc.child(index).nodeSize,
      { scroll: true },
    );
    return true;
  }
  if (!beside) {
    const place = direction < 0 ? 0 : doc.content.size;
    tr.insert(place, view.state.schema.nodes.paragraph.create());
    tr.setSelection(TextSelection.create(tr.doc, place + 1));
    view.dispatch(tr.scrollIntoView());
    return true;
  }
  const $edge = doc.resolve(
    direction < 0 ? position : position + doc.child(index).nodeSize,
  );
  view.dispatch(
    tr.setSelection(TextSelection.near($edge, direction)).scrollIntoView(),
  );
  return true;
}

function chooseBeside(view, direction) {
  const { state } = view;
  const { $cursor } = state.selection;
  if (!$cursor || $cursor.depth !== 1) return false;
  const isAtSide =
    direction < 0
      ? $cursor.parentOffset === 0
      : $cursor.parentOffset === $cursor.parent.content.size;
  if (!isAtSide) return false;
  const index = $cursor.index(0);
  const beside = state.doc.maybeChild(index + direction);
  if (!isPart(beside)) return false;
  const from = $cursor.before(1);
  const to = $cursor.after(1);
  const { tr } = state;
  const isLastLine = index === state.doc.childCount - 1;
  let place = direction < 0 ? from - beside.nodeSize : to;

  if (isEmptyText($cursor.parent) && !isLastLine) {
    tr.delete(from, to);
    if (direction > 0) place = from;
  }
  tr.setSelection(NodeSelection.create(tr.doc, place));
  view.dispatch(tr.scrollIntoView());
  return true;
}

function createRemovedPlugin() {
  return new Plugin({
    key: removedKey,
    state: {
      init: () => null,
      apply(tr, value) {
        const removed = tr.getMeta("removed");
        if (removed !== undefined) return removed;
        return tr.docChanged ? null : value;
      },
    },
  });
}

function createMarksPlugin(desk) {
  let memory = {};

  return new Plugin({
    props: {
      decorations(state) {
        const key = [
          state.doc,
          state.selection,
          removedKey.getState(state),
          desk.stamp,
          desk.hasStarted,
        ];
        if (key.some((value, index) => value !== memory.key?.[index]))
          memory = { key, found: decorate(desk, state) };
        return memory.found;
      },
    },
  });
}

function decorate(desk, state) {
  const { doc, selection } = state;
  const { index: current } = findBlock(selection);
  const photo = findPhoto(state);
  const isBare = doc.childCount === 1 && isEmptyText(doc.firstChild);
  const last =
    isEmptyText(doc.lastChild) && doc.childCount > 1
      ? doc.childCount - 2
      : doc.childCount - 1;
  const found = [];
  const mark = (from, node, attributes, spec) =>
    found.push(Decoration.node(from, from + node.nodeSize, attributes, spec));

  doc.forEach((node, position, index) => {
    const isCurrent = index === current && desk.hasStarted;

    if (isPart(node)) {
      mark(
        position,
        node,
        {
          class: isCurrent ? "w-part is-current" : "w-part",
          "aria-label": describePart(node),
        },
        { isFirst: index === 0, isLast: index >= last, isCurrent },
      );
      if (node.type.name === "pictures")
        node.forEach((child, offset, at) => {
          const isThis = isCurrent && photo?.position === position + 1 + offset;
          mark(
            position + 1 + offset,
            child,
            { class: isThis ? "is-current" : "" },
            { isCurrent: isThis, at, of: node.childCount },
          );
          if (!child.firstChild.content.size)
            mark(position + 2 + offset, child.firstChild, {
              class: "is-empty",
            });
          if (!child.lastChild.content.size)
            mark(
              position + 2 + offset + child.firstChild.nodeSize,
              child.lastChild,
              { class: "is-empty" },
            );
        });
      return;
    }
    if (node.isTextblock && !node.content.size) {
      const hint = {
        heading: "Section heading",
        smallPrint: "Small print",
        paragraph: isBare || isCurrent ? HINT : "",
      }[node.type.name];
      if (hint) mark(position, node, { class: "is-hinted", "data-hint": hint });
    }
  });
  for (const link of listLinks(doc)) {
    if (isDead(desk, link.attrs))
      found.push(
        Decoration.inline(link.from, link.to, {
          class: "is-dead",
          "data-stop": "",
        }),
      );
  }
  const removed = removedKey.getState(state);
  if (removed)
    found.push(
      Decoration.widget(
        Math.min(removed.position, doc.content.size),
        () => createRemovedLine(desk, removed),
        {
          side: -1,
          key: `removed-${removed.position}-${removed.name}`,
          stopEvent: () => true,
          ignoreSelection: true,
        },
      ),
    );
  return DecorationSet.create(doc, found);
}

function createRemovedLine(desk, { name, isKey }) {
  const undo = button("Undo", () => {
    desk.undo();
    desk.editor.view.focus();
  });
  const line = h(
    "div",
    { class: "w-removed w-tool", contenteditable: "false" },
    h("span", { id: "w-removed" }, `${name} removed.`),
    undo,
  );

  undo.setAttribute("aria-describedby", "w-removed");
  if (isKey) desk.say(`${name} removed. Undo brings it back.`);
  else requestAnimationFrame(() => undo.focus({ preventScroll: true }));
  return line;
}

function createFocusPlugin() {
  return new Plugin({
    props: {
      handleTextInput(view, _from, _to, text) {
        return writeBeside(view, text);
      },
    },
    view: () => ({
      update(view, before) {
        const { selection, doc } = view.state;
        if (before.selection.eq(selection) && before.doc.eq(doc)) return;
        const active = document.activeElement;
        const isOnPart = active !== view.dom && active.matches("[data-part]");

        if (!view.dom.contains(active) || (active !== view.dom && !isOnPart))
          return;
        if (
          selection instanceof NodeSelection &&
          selection.$from.depth === 0 &&
          isPart(selection.node)
        )
          focusSelected(view, selection.from);
        else if (isOnPart) view.focus();
      },
    }),
  });
}

function focusSelected(view, position) {
  const element = partElement(view, position);

  if (element && element !== document.activeElement) focusPart(element);
}

function writeBeside(view, text) {
  const { selection, schema, tr } = view.state;

  if (!(selection instanceof NodeSelection)) return false;
  const { position, index } = findBlock(selection);
  const place = position + view.state.doc.child(index).nodeSize;
  const isFree = isEmptyText(view.state.doc.maybeChild(index + 1));

  if (!isFree) tr.insert(place, schema.nodes.paragraph.create());
  tr.insertText(text, place + 1);
  tr.setSelection(TextSelection.create(tr.doc, place + 1 + text.length));
  view.dispatch(tr.scrollIntoView());
  return true;
}

/** Puts the cursor on a new line after the chosen part. */
export function leaveSelectedPart(view) {
  const { selection } = view.state;

  if (selection instanceof NodeSelection) writeBeside(view, "");
}
