import { TextSelection } from "@tiptap/pm/state";
import { count, field, fill, h, icon, put, setValue } from "./dom.js";
import { day, isoDay, fromIsoDay } from "./dates.js";
import { isTextSelected, readSentence } from "./commands.js";
import { cut, remember } from "./story.js";
import { toolButton } from "./views/part.js";

const ADDRESS = /https?:\/\/[^\s<>"“”]+/i;
const NO_SOURCE = "We found none, and the story says so";
const MOST = 200;

const squash = (text) => text.replace(/\s+/g, " ").trim().toLowerCase();

const readBlockWords = remember((node) =>
  squash(node.textBetween(0, node.content.size, " ", " ")),
);

function readAllWords({ attrs, content }) {
  return [
    squash([attrs.title, attrs.standfirst, attrs.photo_line].join(" ")),
    ...content.content.map(readBlockWords),
  ].join(" ");
}

function readFacts(desk) {
  const known = desk.review.facts;
  const words = readAllWords(desk.editor.state.doc);

  return desk.get("facts").map((fact, index) => {
    const reviewed = known[index];
    const isKnown = reviewed?.text === fact.text && !desk.isDirty();
    const isInText = isKnown
      ? reviewed.is_in_text
      : words.includes(squash(fact.text)) && Boolean(fact.text.trim());

    return {
      ...fact,
      isInText,
      isChecked: isInText && Boolean(fact.checked_on),
    };
  });
}

/** Reads the facts, and which of them were checked as they stand in the text. */
export function describeFacts(desk) {
  const facts = readFacts(desk);
  const checked = facts.filter(({ isChecked }) => isChecked).length;

  return { total: facts.length, checked, facts };
}

function findSource(desk, text) {
  const [address] = text.match(ADDRESS) ?? [];
  if (address) return address.replace(/[.,;)]+$/, "");
  const words = squash(text);
  const match = desk
    .get("sources")
    .find(
      ({ who, title, address: own }) =>
        own &&
        [who, title].some(
          (part) => part.length > 3 && words.includes(squash(part)),
        ),
    );

  return match?.address ?? "";
}

function findText(doc, text) {
  const wanted = squash(text);
  if (!wanted) return null;
  let found = null;

  doc.descendants((node, position) => {
    if (found || !node.isTextblock) return !found;
    const letters = [];
    node.descendants((child, offset) => {
      if (child.isText)
        child.text
          .split("")
          .forEach((letter, at) =>
            letters.push({ letter, position: position + 1 + offset + at }),
          );
    });
    const plain = letters
      .filter(
        ({ letter }, at) =>
          !/\s/.test(letter) || !/\s/.test(letters[at - 1]?.letter ?? ""),
      )
      .map(({ letter, position: at }) => ({
        letter: /\s/.test(letter) ? " " : letter.toLowerCase(),
        position: at,
      }));
    const start = plain
      .map(({ letter }) => letter)
      .join("")
      .indexOf(wanted);
    if (start < 0) return true;
    found = {
      from: plain[start].position,
      to: plain[Math.min(start + wanted.length, plain.length) - 1].position + 1,
    };
    return false;
  });
  return found;
}

/** Draws the facts, each with its source and its tick. */
export function createFacts(desk, { onleave } = {}) {
  const list = h("ul", { class: "w-facts", role: "list" });
  const none = h(
    "p",
    { class: "w-hint" },
    "Sentences that need a source. Choose one in the text, then add it here.",
  );
  const add = toolButton("Add a fact", () => {
    const { state, view } = desk.editor;
    const words = isTextSelected(state)
      ? state.doc.textBetween(state.selection.from, state.selection.to, " ")
      : desk.hasStarted
        ? readSentence(view)
        : "";
    const facts = desk.get("facts");
    if (facts.length >= MOST) return;
    openIndex = facts.length;
    desk.set(
      "facts",
      [...facts, { text: cut(words, 600), source: "", checked_on: "" }],
      "the new fact",
    );
    draw();
    list.lastElementChild?.querySelector("textarea")?.focus();
  });
  const element = h("div", { class: "w-fact-list" }, list, none, add);
  let openIndex = -1;
  let drawn = "";

  const change = (index, values, step = "the fact") => {
    const facts = desk
      .get("facts")
      .map((fact, at) => (at === index ? { ...fact, ...values } : fact));
    desk.set("facts", facts, step, `facts-${index}-${Object.keys(values)[0]}`);
  };

  function show(text) {
    const place = findText(desk.editor.state.doc, text);
    const wanted = squash(text);

    onleave?.();
    desk.closeSheet();
    if (place) {
      const { view, state } = desk.editor;
      desk.start();
      view.dispatch(
        state.tr
          .setSelection(TextSelection.create(state.doc, place.from, place.to))
          .scrollIntoView(),
      );
      view.focus();
      return;
    }
    for (const [name, control] of [
      ["title", desk.opening.title],
      ["standfirst", desk.opening.answer],
    ]) {
      if (!squash(desk.get(name)).includes(wanted)) continue;
      control.focus();
      const start = squash(desk.get(name)).indexOf(wanted);
      control.setSelectionRange(start, start + text.trim().length);
      return;
    }
    desk.say("The sentence is not in the text any more.");
  }

  function createRow(fact, index) {
    const checkbox = h("input", {
      type: "checkbox",
      checked: fact.isChecked,
      onchange: () =>
        change(
          index,
          { checked_on: checkbox.checked ? isoDay() : "" },
          "the check of a fact",
        ),
    });
    const isOpen = index === openIndex;
    const source = findSource(desk, fact.source);
    const wasChecked = fact.checked_on && !fact.isInText;
    const buttons = [
      source
        ? h(
            "a",
            {
              class: "w-button is-small",
              href: source,
              target: "_blank",
              rel: "noopener noreferrer",
            },
            "Open the source",
            icon("open"),
          )
        : null,
      fact.isInText
        ? toolButton("Show it in the text", () => show(fact.text))
        : null,
      fact.source.trim() || isOpen
        ? null
        : toolButton("Add a source", () => open(index, "source")),
      fact.source.trim()
        ? null
        : toolButton(NO_SOURCE, () => {
            change(index, { source: `${NO_SOURCE}.` }, "the source of a fact");
            close(index);
          }),
      toolButton(isOpen ? "Done" : "Change", () =>
        isOpen ? close(index) : open(index, "text"),
      ),
      toolButton("Take it out", () => remove(index)),
    ];

    put(checkbox, "disabled", !fact.isInText || !fact.text.trim());
    return h(
      "li",
      { "data-index": index },
      h(
        "label",
        { class: "w-choice" },
        checkbox,
        h(
          "span",
          {},
          fact.text || "A sentence of the text",
          isOpen ? null : h("small", {}, fact.source || "No source yet"),
          wasChecked
            ? h(
                "small",
                { class: "w-stops" },
                `The sentence has changed since it was checked on ${day(fromIsoDay(fact.checked_on))}.`,
              )
            : fact.isChecked
              ? h("small", {}, `Checked on ${day(fromIsoDay(fact.checked_on))}`)
              : null,
          !fact.isInText && !wasChecked && fact.text.trim()
            ? h(
                "small",
                { class: "w-stops" },
                "This sentence is not in the text.",
              )
            : null,
        ),
      ),
      isOpen ? createEditor(index) : null,
      h("span", { class: "w-moves" }, buttons),
    );
  }

  function createEditor(index) {
    const text = h("textarea", {
      maxlength: 600,
      oninput: () => change(index, { text: cut(text.value, 600) }),
    });
    const source = h("textarea", {
      maxlength: 500,
      oninput: () => change(index, { source: cut(source.value, 500) }),
    });
    const fact = desk.get("facts")[index];

    setValue(text, fact?.text);
    setValue(source, fact?.source);
    return h(
      "div",
      { class: "w-fields" },
      field("Sentence, as it stands in the text", text, { name: "text" }),
      field("Source", source, { name: "source" }),
    );
  }

  function open(index, name) {
    openIndex = index;
    draw();
    list.children[index]
      ?.querySelector(`[data-field="${name}"] textarea`)
      ?.focus();
  }

  function close(index) {
    openIndex = -1;
    draw();
    focusRow(list.children[index]);
  }

  function focusRow(row) {
    const control =
      row?.querySelector("input:not(:disabled)") ??
      row?.querySelector("button");

    (control ?? add).focus();
  }

  function remove(index) {
    openIndex = -1;
    desk.set(
      "facts",
      desk.get("facts").filter((_, at) => at !== index),
      "the removal of a fact",
    );
    draw();
    focusRow(list.children[index] ?? list.children[index - 1]);
  }

  function draw() {
    const facts = readFacts(desk);
    if (openIndex >= facts.length) openIndex = -1;
    const key = JSON.stringify([
      openIndex,
      desk.get("sources").length,
      facts.map((fact, index) =>
        index === openIndex ? [fact.isChecked] : fact,
      ),
    ]);

    none.hidden = facts.length > 0;
    if (key === drawn) {
      const row = list.children[openIndex];
      for (const name of ["text", "source"]) {
        const control = row?.querySelector(`[data-field="${name}"] textarea`);
        if (control) setValue(control, facts[openIndex][name]);
      }
      return;
    }
    const focus = list.contains(document.activeElement)
      ? describeFocus(document.activeElement)
      : null;
    drawn = key;
    fill(list, facts.map(createRow));
    if (focus) restoreFocus(focus);
  }

  function describeFocus(control) {
    const index = control.closest("li")?.dataset.index;
    const holder = control.closest("[data-field]")?.dataset.field;

    return { index, holder, tag: control.tagName, words: control.textContent };
  }

  function restoreFocus({ index, holder, tag, words }) {
    const row = list.children[index];
    const same = holder
      ? row?.querySelector(`[data-field="${holder}"] textarea`)
      : [...(row?.querySelectorAll(tag) ?? [])].find(
          (control) => control.textContent === words,
        );
    same?.focus({ preventScroll: true });
  }

  return {
    element,
    draw,
    focus(index = 0) {
      const row = list.children[index] ?? list.firstElementChild;

      focusRow(row);
      row?.scrollIntoView({ block: "center" });
    },
    countWords: () => {
      const { total, checked } = describeFacts(desk);
      return count(
        total,
        `${checked} of 1 fact checked`,
        `${checked} of ${total} facts checked`,
      );
    },
  };
}
