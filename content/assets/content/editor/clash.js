import { button, h } from "./dom.js";
import { atStamp, stamp } from "./dates.js";
import { openDialog } from "./dialog.js";
import { readWords, sameStory } from "./story.js";

const NAMES = [
  [["title"], "the title"],
  [["standfirst"], "the answer"],
  [
    ["opening", "piece", "cut", "photo", "photo_alt", "photo_line"],
    "the main picture",
  ],
  [["topic"], "the topic"],
  [["pages", "fact", "question", "short_name"], "the pages in the shop"],
  [["search_title", "search_description", "slug"], "the search result"],
  [["facts"], "the facts"],
  [["sources"], "the sources"],
];

function splitSections(body) {
  const sections = new Map();
  let name = "the beginning of the text";

  for (const block of body.content) {
    if (block.type === "heading") {
      name = readWords(block).trim() || "a section without a heading";
      while (sections.has(name)) name += " (again)";
    }
    sections.set(name, [...(sections.get(name) ?? []), block]);
  }
  return sections;
}

function listDifferences(mine, theirs) {
  const names = NAMES.filter(
    ([fields]) =>
      !fields.every((name) =>
        sameStory({ v: mine[name] }, { v: theirs[name] }),
      ),
  ).map(([, name]) => name);
  const own = splitSections(mine.body);
  const other = splitSections(theirs.body);
  const headings = new Set([...own.keys(), ...other.keys()]);

  for (const name of headings)
    if (!sameStory({ v: own.get(name) }, { v: other.get(name) }))
      names.push(/^(the|a) /.test(name) ? name : `“${name}”`);
  if (!names.length && !sameStory(mine.body, theirs.body))
    names.push("the order of the sections");
  return names;
}

/** Asks which text to use when another window saved a different one. */
export function askClash(desk, { state, mine }) {
  return new Promise((resolve) => {
    const savedAt = state.state.saved_at ?? Date.now();
    const names = listDifferences(mine, state.data);
    let answer = null;
    const choose = (value) => () => {
      answer = value;
      dialog.close();
    };
    const dialog = openDialog({
      title: "This story is open in two places",
      name: "is-question",
      body: [
        h(
          "p",
          {},
          `It was saved in another window ${atStamp(savedAt)}, after you opened it here.`,
        ),
        names.length
          ? h("p", {}, `These parts differ: ${names.join(", ")}.`)
          : null,
      ],
      foot: h(
        "div",
        { class: "w-foot-choice" },
        h(
          "span",
          { class: "w-moves" },
          button(`Use the text from ${stamp(savedAt)}`, choose("theirs")),
          button("Use the text in this window", choose("mine")),
        ),
        h(
          "p",
          { class: "w-hint" },
          "The text you do not use stays under Versions.",
        ),
      ),
      onclose: () => resolve(answer),
    });
  });
}
