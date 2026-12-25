import {
  field,
  fill,
  h,
  icon,
  select,
  setValue,
  showError,
  sign,
} from "./dom.js";
import { readAddress } from "./finder.js";
import { cut, schema } from "./story.js";
import { toolButton } from "./views/part.js";

const MOST = 40;
const languageNames = new Intl.DisplayNames("en", { type: "language" });
const LANGUAGES = schema.story.sources.of.language.of.map((value) => ({
  value,
  label: languageNames.of(value || "en"),
}));
const EMPTY = { who: "", title: "", address: "", language: "" };

/** Returns what the story keeps of the words in a field. */
const read = ({ dataset, maxLength, value }) =>
  dataset.name === "address"
    ? cut(readAddress(value), maxLength)
    : cut(value.trimStart(), maxLength);

/** Draws the sources that stand at the end of the story. */
export function createSources(desk) {
  const list = h("ul", { class: "w-sources", role: "list" });
  const add = toolButton("Add a source", () => {
    const sources = desk.get("sources");
    if (sources.length >= MOST) return;
    openIndex = sources.length;
    desk.set("sources", [...sources, { ...EMPTY }], "the new source");
    draw();
    list.lastElementChild.querySelector("input")?.focus();
  });
  const element = h("div", { class: "w-fact-list" }, list, add);
  let openIndex = -1;
  let drawn = "";
  let language = null;

  const change = (index, name, value) =>
    desk.set(
      "sources",
      desk
        .get("sources")
        .map((row, at) => (at === index ? { ...row, [name]: value } : row)),
      "the source",
      `sources-${index}-${name}`,
    );

  function createEditor(index, row) {
    const text = (name, label, limit) => {
      const control = h("input", {
        type: name === "address" ? "url" : "text",
        maxlength: limit,
        "data-name": name,
        oninput: () => change(index, name, read(control)),
        onchange: () => {
          const isRefused = control.value.trim() !== "" && !read(control);

          if (!isRefused) setValue(control, read(control));
          showError(
            control,
            isRefused ? "This is not the address of a page." : "",
          );
        },
      });
      control.value = row[name];
      return field(label, control, { name });
    };
    language = select(LANGUAGES, {
      value: row.language,
      onchange: (value) => change(index, "language", value),
    });

    return h(
      "div",
      { class: "w-fields" },
      text("who", "Who it is from", 200),
      text("title", "Title", 300),
      text("address", "Address", 500),
      field("Language", language, { name: "language" }),
    );
  }

  function createRow(row, index) {
    const isOpen = index === openIndex;
    const name = [row.who, row.title].filter(Boolean).join(": ");

    return h(
      "li",
      { "data-index": index },
      h("p", {}, name || row.address || "A source without a name"),
      isOpen ? createEditor(index, row) : null,
      h(
        "span",
        { class: "w-moves" },
        row.address
          ? h(
              "a",
              {
                class: "w-button is-small",
                href: row.address,
                target: "_blank",
                rel: "noopener noreferrer",
              },
              "Open the source",
              icon("open"),
            )
          : null,
        toolButton(isOpen ? "Done" : "Change", () => {
          openIndex = isOpen ? -1 : index;
          draw();
          const again = list.children[index];
          again?.querySelector(isOpen ? "button" : "input")?.focus();
        }),
        sign("close", `Remove ${name || "the source"}`, () => {
          openIndex = -1;
          desk.set(
            "sources",
            desk.get("sources").filter((_, at) => at !== index),
            "the removal of a source",
          );
          draw();
          (list.children[index] ?? list.children[index - 1] ?? element)
            .querySelector("button")
            ?.focus();
        }),
      ),
    );
  }

  function draw() {
    const sources = desk.get("sources");
    if (openIndex >= sources.length) openIndex = -1;
    const key = JSON.stringify([
      openIndex,
      sources.map((row, index) => (index === openIndex ? "open" : row)),
    ]);

    add.hidden = sources.length >= MOST;
    if (key === drawn) {
      for (const control of list.querySelectorAll("[data-name]")) {
        const value = sources[openIndex][control.dataset.name];
        if (read(control) === value) continue;
        setValue(control, value);
        showError(control, "");
      }
      if (openIndex >= 0) language.value = sources[openIndex].language;
      return;
    }
    drawn = key;
    fill(list, sources.map(createRow));
  }

  return { element, draw };
}
