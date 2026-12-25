import {
  addColumnAfter,
  addRowAfter,
  deleteColumn,
  deleteRow,
  isInTable,
  TableMap,
} from "@tiptap/pm/tables";
import { h, setOff } from "../dom.js";
import { goInto } from "../parts.js";
import { createArea, createHead, createPart, toolButton } from "./part.js";

const MOST_COLUMNS = 4;
const LEAST_COLUMNS = 2;
const LEAST_ROWS = 2;

/** Shows a table with the buttons for its rows and columns. */
export function comparison(desk) {
  return (props) => {
    const { editor } = props;
    const { view } = editor;
    let part = null;
    const contentDOM = h("div", { class: "j-table-box" });
    const caption = createArea(() => part, "Title of the table", "caption", {
      limit: 200,
      step: "the title of the table",
      className: "w-caption",
    });
    const isInside = () =>
      isInTable(editor.state) &&
      contentDOM.contains(view.domAtPos(editor.state.selection.from).node);
    const run = (command) => () => {
      if (!isInside())
        goInto(view, [...contentDOM.querySelectorAll("[data-stop]")].at(-1));
      command(editor.state, (tr) => {
        keepHeaders(tr, props.getPos() + 1);
        view.dispatch(tr.setMeta("step", "the change to the table"));
      });
      view.focus();
    };
    const addColumn = toolButton("Add a column", run(addColumnAfter));
    const removeRow = toolButton("Remove this row", run(deleteRow));
    const removeColumn = toolButton("Remove this column", run(deleteColumn));
    const head = createHead(desk, props);
    const dom = h(
      "figure",
      { class: "j-compare" },
      head.dom,
      caption.wrapper,
      contentDOM,
      h(
        "div",
        { class: "w-table-tools w-tool", contenteditable: "false" },
        toolButton("Add a row", run(addRowAfter)),
        addColumn,
        removeRow,
        removeColumn,
      ),
    );

    return createPart(desk, props, {
      dom,
      contentDOM,
      head,
      draw(node, current) {
        part = current;
        const table = node.firstChild;
        const columns = table.firstChild.childCount;
        caption.draw(node);
        setOff(
          addColumn,
          columns >= MOST_COLUMNS && "A table has at most four columns",
        );
        setOff(
          removeColumn,
          columns <= LEAST_COLUMNS && "A table has at least two columns",
        );
        setOff(
          removeRow,
          table.childCount <= LEAST_ROWS && "A table has at least two rows",
        );
      },
    });
  };
}

function keepHeaders(tr, position) {
  const table = tr.doc.nodeAt(position);
  const { map, width } = TableMap.get(table);
  const { tableHeader } = table.type.schema.nodes;

  map.forEach((offset, index) => {
    const isEdge = index < width || index % width === 0;
    if (isEdge && table.nodeAt(offset).type !== tableHeader)
      tr.setNodeMarkup(position + 1 + offset, tableHeader);
  });
}
