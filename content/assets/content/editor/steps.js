import {
  redoDepth,
  redoNoScroll,
  undoDepth,
  undoNoScroll,
} from "@tiptap/pm/history";

const TOGETHER = 1500;
const TYPING = "your typing";

/** Names the steps of undo and redo, and joins the letters of one go into one. */
export function createSteps(desk) {
  let done = [];
  let undone = [];
  let depth = 0;
  let last = null;
  let number = 0;
  let isTravelling = false;

  function group(tr, key, name) {
    const now = Date.now();

    if (last?.key !== key || now - last.at > TOGETHER) {
      number += 1;
      last = { key, id: `field-${number}` };
    }
    last.at = now;
    tr.setMeta("composition", last.id);
    if (name) tr.setMeta("step", name);
  }

  function note(transaction) {
    if (isTravelling || !transaction.docChanged) return;
    if (transaction.getMeta("addToHistory") === false) return;
    const now = undoDepth(desk.editor.state);
    const name = transaction.getMeta("step");

    if (transaction.getMeta("composition") !== last?.id) last = null;
    if (now > depth) done.push(name ?? TYPING);
    else if (name && done.length) done[done.length - 1] = name;
    if (now < depth) done = done.slice(-now);
    undone = [];
    depth = now;
    desk.events.emit("steps");
  }

  function travel(run, from, to, words) {
    const { state, view } = desk.editor;
    const before = state.doc;

    isTravelling = true;
    const isMoved = run(state, view.dispatch);
    isTravelling = false;
    if (!isMoved) return;
    const name = from.pop() ?? TYPING;
    to.push(name);
    depth = undoDepth(desk.editor.state);
    last = null;
    desk.say(`${words}: ${name}`);
    desk.events.emit("steps");
    desk.events.emit("travel", { before, after: desk.editor.state.doc });
  }

  return {
    group,
    note,
    undo: () => travel(undoNoScroll, done, undone, "Undone"),
    redo: () => travel(redoNoScroll, undone, done, "Done again"),
    canUndo: () => undoDepth(desk.editor.state) > 0,
    canRedo: () => redoDepth(desk.editor.state) > 0,
  };
}
