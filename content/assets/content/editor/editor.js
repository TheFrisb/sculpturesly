import { EditorState, NodeSelection } from "@tiptap/pm/state";
import { EditorView } from "@tiptap/pm/view";
import { createPlugins } from "./typing.js";

/** Puts the text into an element; `onchange` hears of every transaction. */
export function createEditor({
  element,
  schema,
  content,
  behaviour,
  views,
  props,
  onchange,
}) {
  let view = null;
  const editor = {
    schema,
    get view() {
      return view;
    },
    get state() {
      return view.state;
    },
  };
  const drawWith = (create) => (node, own, getPos, decorations) => {
    view = own;
    return create({ node, editor, getPos, decorations });
  };

  view = new EditorView(element, {
    ...props,
    nodeViews: Object.fromEntries(
      Object.entries(views).map(([name, create]) => [name, drawWith(create)]),
    ),
    state: EditorState.create({
      doc: schema.nodeFromJSON(content),
      plugins: createPlugins(schema, behaviour),
    }),
    dispatchTransaction(transaction) {
      const { state, transactions } = view.state.applyTransaction(transaction);
      if (!transactions.includes(transaction)) return;
      const settle = holdStill(view, state);

      view.updateState(state);
      settle?.();
      onchange(transaction);
    },
  });
  view.dom.editor = editor;
  return editor;
}

function holdStill(view, next) {
  if (next.doc !== view.state.doc) return null;
  const element = findAnchor(view, next.selection);
  const box = element?.getBoundingClientRect();
  const { scrollY: start } = window;

  if (!box || box.bottom < 0 || box.top > innerHeight) return null;
  return () => {
    const { top } = element.getBoundingClientRect();
    const grown = top - box.top + window.scrollY - start;

    if (Math.abs(grown) > 1)
      window.scrollBy({ top: top - box.top, behavior: "instant" });
  };
}

function findAnchor(view, selection) {
  const { activeElement } = document;
  if (activeElement !== view.dom && view.dom.contains(activeElement))
    return activeElement;
  if (selection instanceof NodeSelection) return view.nodeDOM(selection.from);
  const { node } = view.domAtPos(selection.head);

  return node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
}
