import {
  baseKeymap,
  chainCommands,
  createParagraphNear,
  joinTextblockBackward,
  joinTextblockForward,
  liftEmptyBlock,
  setBlockType,
  splitBlockKeepMarks,
} from "@tiptap/pm/commands";
import { dropCursor } from "@tiptap/pm/dropcursor";
import { gapCursor } from "@tiptap/pm/gapcursor";
import { history } from "@tiptap/pm/history";
import {
  InputRule,
  inputRules,
  textblockTypeInputRule,
  undoInputRule,
  wrappingInputRule,
} from "@tiptap/pm/inputrules";
import { keymap } from "@tiptap/pm/keymap";
import { liftListItem, splitListItemKeepMarks } from "@tiptap/pm/schema-list";
import { Plugin } from "@tiptap/pm/state";
import { tableEditing } from "@tiptap/pm/tables";
import { switchMark } from "./commands.js";

const HISTORY = { depth: 400, newGroupDelay: 600 };
const STARS = /(^|[\s(“‘])(\*\*|\*)([^\s*](?:[^*]*[^\s*])?)\2$/;

function createRules({ nodes, marks }) {
  return inputRules({
    rules: [
      textblockTypeInputRule(/^(#{1,3})\s$/, nodes.heading, ([, signs]) => ({
        level: signs.length > 2 ? 3 : 2,
      })),
      wrappingInputRule(/^\s*([-*])\s$/, nodes.bulletList),
      wrappingInputRule(/^(\d+)[.)]\s$/, nodes.orderedList),
      new InputRule(STARS, (state, [, before, signs, words], start, end) => {
        const type = signs.length > 1 ? marks.bold : marks.italic;
        const { parent } = state.doc.resolve(start);
        const from = start + before.length;
        const { tr } = state;

        if (!parent.type.allowsMarkType(type)) return null;
        return tr
          .delete(end - signs.length + 1, end)
          .delete(from, from + signs.length)
          .addMark(from, from + words.length, type.create())
          .removeStoredMark(type);
      }),
    ],
  });
}

const isInItem = ({ selection: { $from, empty } }) =>
  empty && $from.depth > 1 && $from.node(-1).type.name === "listItem";

function listKeys({ nodes }) {
  const lift = liftListItem(nodes.listItem);

  function atStart(state, dispatch, view) {
    const { $from, $cursor } = state.selection;

    if (isInItem(state) && !$from.parentOffset && !$from.index(-1))
      return lift(state, dispatch);
    const before =
      $cursor?.parentOffset === 0 && $cursor.depth === 1
        ? state.doc.resolve($cursor.before()).nodeBefore
        : null;
    return (
      /List$/.test(before?.type.name) &&
      joinTextblockBackward(state, dispatch, view)
    );
  }

  function atEnd(state, dispatch, view) {
    const { $from } = state.selection;

    return (
      isInItem(state) &&
      $from.parentOffset === $from.parent.content.size &&
      joinTextblockForward(state, dispatch, view)
    );
  }

  return {
    Enter: splitListItemKeepMarks(nodes.listItem),
    Backspace: atStart,
    Delete: atEnd,
  };
}

function markKeys({ marks }) {
  const change = (type) => (state, dispatch) =>
    switchMark(type)(state, dispatch) || true;

  return { "Mod-b": change(marks.bold), "Mod-i": change(marks.italic) };
}

function makeFirstPlain(state, dispatch) {
  const { paragraph } = state.schema.nodes;
  const { $cursor } = state.selection;
  const isFirst = $cursor?.pos === 1 && $cursor.parent.type !== paragraph;

  return isFirst && setBlockType(paragraph)(state, dispatch);
}

const plainKeys = {
  ...baseKeymap,
  Enter: chainCommands(
    createParagraphNear,
    liftEmptyBlock,
    splitBlockKeepMarks,
  ),
  Backspace: chainCommands(undoInputRule, makeFirstPlain, baseKeymap.Backspace),
};

function keepLastLine(transactions, _before, state) {
  const { doc, selection, tr } = state;
  const { paragraph } = state.schema.nodes;
  const { lastChild: last, childCount } = doc;
  const end = doc.content.size;
  const isFree = (node) => node?.type === paragraph && !node.childCount;

  if (last.type !== paragraph) tr.insert(end, paragraph.create());
  else if (
    isFree(last) &&
    isFree(doc.maybeChild(childCount - 2)) &&
    selection.to < end - last.nodeSize &&
    transactions.some(({ docChanged }) => docChanged)
  )
    tr.delete(end - last.nodeSize, end);
  else return null;
  return tr.setMeta("addToHistory", false);
}

/** Lists what happens while somebody types; what stands first is asked first. */
export const createPlugins = (schema, behaviour) => [
  keymap(behaviour.keys),
  ...behaviour.plugins,
  createRules(schema),
  keymap(listKeys(schema)),
  keymap(markKeys(schema)),
  keymap(plainKeys),
  history(HISTORY),
  gapCursor(),
  dropCursor({ class: "w-drop", color: false, width: 3 }),
  tableEditing(),
  new Plugin({ appendTransaction: keepLastLine }),
];
