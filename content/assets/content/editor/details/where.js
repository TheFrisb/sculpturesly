import {
  count,
  field,
  fill,
  h,
  icon,
  select,
  setValue,
  sign,
  write,
} from "../dom.js";
import { pick } from "../finder.js";
import { cut } from "../story.js";
import { toolButton } from "../views/part.js";
import { group } from "./group.js";
import { createSample } from "./sample.js";

const FACT_PLACES = [
  { value: "", label: "Nowhere" },
  { value: "material", label: "Material" },
  { value: "outdoors", label: "Outdoors" },
  { value: "care", label: "Care" },
  { value: "size", label: "Size" },
  { value: "weight", label: "Weight" },
  { value: "about", label: "About the piece" },
];

/** Shows where readers find the story: its topic, its pages and its card. */
export function createWhere(desk) {
  const topic = select([], {
    onchange: (value) =>
      desk.set("topic", value ? Number(value) : null, "the topic"),
  });
  const pages = h("ul", { class: "w-chips", role: "list" });
  const add = toolButton("Add", async () => {
    const card = await pick(desk, {
      title: "Pages in the shop",
      kinds: ["page"],
    });
    if (card) desk.addPage(card);
  });
  add.prepend(icon("plus"));
  add.setAttribute("aria-label", "Add a page in the shop");
  const reach = h("p", { class: "w-reach" });
  const fact = select(FACT_PLACES, {
    onchange: (value) => desk.set("fact", value, "the place beside a piece"),
  });
  const question = h("textarea", {
    class: "w-line",
    maxlength: 120,
    oninput: () =>
      desk.set(
        "question",
        cut(question.value.replace(/\n/g, " "), 120),
        "the question",
      ),
  });
  const shortName = h("input", {
    type: "text",
    maxlength: 60,
    oninput: () =>
      desk.set("short_name", cut(shortName.value, 60), "the short name"),
  });
  const truth = h("div", { class: "w-choices" });
  const truthGroup = h(
    "fieldset",
    { class: "w-field" },
    h("legend", { class: "w-label" }, "True for the pieces of"),
    truth,
  );
  const sample = createSample(desk);
  const topicField = field("Topic", topic, { name: "topic" });
  const questionField = field("Question there", question, {
    help: "As a buyer asks it.",
    name: "question",
  });
  const element = group(
    "Where readers find it",
    "where",
    topicField,
    h(
      "div",
      { class: "w-field", "data-field": "pages" },
      h("h3", { class: "w-label" }, "Pages in the shop"),
      pages,
      add,
      h(
        "p",
        { class: "w-help" },
        "Taken from the links in the text. Remove a page that the text only mentions.",
      ),
      reach,
    ),
    field("On the page of a piece, beside", fact, { name: "fact" }),
    questionField,
    truthGroup,
    field("Short name", shortName, {
      help: "For “Look it up”, such as “how it is made”.",
      name: "short_name",
    }),
    h("h3", { class: "w-label" }, "In the lists"),
    sample.element,
  );
  let drawnTopics = "";

  function drawNames(about) {
    fill(
      pages,
      about.map((page, index) => {
        const name = desk.nameOf(page);
        return h(
          "li",
          { class: "w-chip-box" },
          h("span", {}, name),
          sign("close", `Remove ${name}`, () => {
            desk.removePage(page);
            drawPages();
            const left = pages.querySelectorAll("button");
            (left[index] ?? left[index - 1] ?? add).focus();
          }),
        );
      }),
    );
    pages.hidden = !about.length;
    fill(
      truth,
      about.map((page) => {
        const box = h("input", {
          type: "checkbox",
          onchange: () => desk.setPage(page, { is_on_pieces: box.checked }),
        });
        return h(
          "label",
          { class: "w-choice" },
          box,
          h("span", {}, desk.nameOf(page)),
        );
      }),
    );
  }

  function drawPages() {
    const about = desk.listPages().filter(({ is_about: isAbout }) => isAbout);
    const key = JSON.stringify(
      about.map((page) => [page.kind, page.id, desk.nameOf(page)]),
    );

    truthGroup.hidden = !desk.get("fact") || !about.length;
    if (pages.dataset.drawn !== key) {
      pages.dataset.drawn = key;
      drawNames(about);
    }
    truth.querySelectorAll("input").forEach((box, index) => {
      box.checked = about[index].is_on_pieces;
    });
  }

  return {
    element,
    topic,
    question,
    findTruth: () => truth.querySelector("input"),
    draw() {
      const { topics } = desk.state;
      const key = JSON.stringify(topics);
      if (key !== drawnTopics) {
        drawnTopics = key;
        fill(
          topic,
          h("option", { value: "" }, "Choose a topic"),
          topics.map(({ id, name }) => h("option", { value: id }, name)),
        );
      }
      topic.value = desk.get("topic") ?? "";
      fact.value = desk.get("fact");
      setValue(question, desk.get("question"));
      setValue(shortName, desk.get("short_name"));
      questionField.hidden = !desk.get("fact");
      write(
        reach,
        `Shown on ${count(desk.review.reach, "the page of 1 piece", "the pages of up to {n} pieces")}.`,
      );
      reach.hidden = !desk.review.reach;
      drawPages();
      sample.draw();
    },
  };
}
