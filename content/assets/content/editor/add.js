import { NodeSelection, TextSelection } from "@tiptap/pm/state";
import { openMenu } from "./menu.js";
import {
  findBlock,
  insertPart,
  isEmptyText,
  openPart,
  putCursor,
  showWhole,
} from "./parts.js";

const COLUMNS = 3;
const ROWS = 3;

const cell = (type) => ({ type, content: [{ type: "paragraph" }] });

const newTable = () => ({
  type: "comparison",
  content: [
    {
      type: "table",
      content: Array.from({ length: ROWS }, (_, row) => ({
        type: "tableRow",
        content: Array.from({ length: COLUMNS }, (_, column) =>
          cell(row === 0 || column === 0 ? "tableHeader" : "tableCell"),
        ),
      })),
    },
  ],
});

const KINDS = [
  { label: "Text", node: { type: "paragraph" } },
  {
    label: "Section heading",
    help: "Listed in the contents",
    node: { type: "heading", attrs: { level: 2 } },
  },
  {
    label: "Pictures",
    help: "Your own, or of a piece. One or several",
    isPictures: true,
  },
  {
    label: "Row of pieces",
    help: "Chosen by a rule, or one by one",
    node: { type: "pieceRow", attrs: {} },
    isPart: true,
  },
  {
    label: "Table",
    help: "Two to four columns",
    make: newTable,
    isPart: true,
  },
  {
    label: "List",
    help: "With dots or numbers",
    node: {
      type: "bulletList",
      content: [{ type: "listItem", content: [{ type: "paragraph" }] }],
    },
  },
  {
    label: "Small print",
    help: "Where a number comes from",
    node: { type: "smallPrint" },
  },
];

/** Opens the list of parts and puts the chosen one after the block at the cursor. */
export function openAdd(desk, { anchor = null, after = null } = {}) {
  const { editor } = desk;

  desk.start();
  const place = () => {
    if (after === null) return null;
    const { doc } = editor.state;
    const index = Math.min(after, doc.childCount - 1);
    let position = 0;
    for (let at = 0; at < index; at += 1) position += doc.child(at).nodeSize;
    return { position, index };
  };

  openMenu({
    title: "Add a part",
    anchor: anchor ?? cursorAnchor(editor.view),
    items: KINDS.map((kind) => ({
      ...kind,
      run() {
        if (kind.isPictures) {
          const at = place();
          if (at) choosePlace(editor.view, at);
          desk.choosePhotos({});
          return;
        }
        const position = insertPart(
          editor.view,
          kind.make?.() ?? kind.node,
          place(),
        );
        if (kind.isPart) openPart(editor.view, position);
        else putCursor(editor.view, position + 1);
        showWhole(editor.view, position);
      },
    })),
    onclose: () => editor.view.focus(),
  });
}

function choosePlace(view, { position, index }) {
  const { doc, tr } = view.state;
  const node = doc.child(index);

  tr.setSelection(
    node.isTextblock
      ? TextSelection.create(doc, position + node.nodeSize - 1)
      : node.type.spec.selectable === false
        ? TextSelection.near(doc.resolve(position + node.nodeSize), -1)
        : NodeSelection.create(doc, position),
  );
  view.dispatch(tr);
}

function cursorAnchor(view) {
  const { state } = view;
  const { position, index } = findBlock(state.selection);
  const element = view.nodeDOM(position);

  if (element instanceof HTMLElement && !isEmptyText(state.doc.child(index)))
    return element;
  return {
    getBoundingClientRect: () => view.coordsAtPos(state.selection.from),
  };
}
