import { h, isMac } from "./dom.js";
import { openDialog } from "./dialog.js";

const MOD = isMac ? "Cmd" : "Ctrl";
const MOVE = isMac ? "Ctrl+Shift" : "Alt+Shift";
const KEYS = [
  [["Tab", "Shift+Tab"], "To the next stop, or to the one before"],
  [["F6", "Shift+F6"], "To the next area, or to the one before"],
  [["Escape"], "Closes what is open, or leads back from inside a part"],
  [["/"], "On an empty line: the list of parts"],
  [["@"], "The list for links, while you write"],
  [[`${MOD}+K`], "The list for links, for the chosen words"],
  [[`${MOD}+B`, `${MOD}+I`], "Bold, italic"],
  [[`${MOD}+Z`, `${MOD}+Shift+Z`], "Undo, Redo"],
  [[`${MOD}+S`], "Saves now. It also happens by itself"],
  [
    [`${MOVE}+Up`, `${MOVE}+Down`],
    "Moves a part, a photo or a whole section by one place",
  ],
  [["Enter"], "Opens the part that is chosen"],
  [
    ["Backspace", "Delete"],
    "Beside a part: the first press chooses it, the second takes it out",
  ],
  [[`${MOD}+/`], "This list"],
];

/** Lists the keys of the screen. */
export function showKeys() {
  openDialog({
    title: "Keys",
    name: "is-keys",
    isRead: true,
    body: h(
      "dl",
      { class: "w-keys" },
      KEYS.map(([keys, words]) =>
        h(
          "div",
          {},
          h(
            "dt",
            {},
            keys.map((key) => h("kbd", {}, key)),
          ),
          h("dd", {}, words),
        ),
      ),
    ),
  });
}
