import { count, fill, h, icon, write } from "../dom.js";
import { describeFacts } from "../facts.js";
import {
  buttonOf,
  headProblems,
  isNewStory,
  listNeeds,
  listProblems,
} from "../problems.js";
import { toolButton } from "../views/part.js";
import { group } from "./group.js";

/** Draws what is to be fixed, each point with the button that leads to its place. */
export function drawProblems(desk, list, problems, { onleave } = {}) {
  const key = JSON.stringify(problems);
  if (list.dataset.drawn === key) return;

  list.dataset.drawn = key;
  fill(
    list,
    problems.map((problem) =>
      h(
        "li",
        {},
        icon("stop"),
        h("span", {}, problem.text),
        problem.field === null
          ? null
          : toolButton(buttonOf(problem), () => {
              onleave?.();
              desk.show(problem);
            }),
      ),
    ),
  );
}

/** Shows what is to be fixed, the facts to check and what could be better. */
export function createBefore(desk) {
  const list = h("ul", { class: "w-problems", role: "list" });
  const advice = h("ul", { class: "w-advice", role: "list" });
  const facts = h("p", { class: "w-line-row" });
  const checkThem = toolButton("Check them", () =>
    desk.show({ code: "open_facts", field: "facts", item: 0 }),
  );
  const factWords = h("span", {});
  const element = group("Before you publish", "before", list, facts, advice);
  const heading = element.querySelector("h2");
  facts.append(factWords, checkThem);

  return {
    element,
    draw() {
      const isNew = isNewStory(desk);
      const problems = listProblems(desk);
      const { total, checked } = describeFacts(desk);

      element.classList.toggle("is-new", isNew);
      write(
        heading,
        isNew || !problems.length
          ? "Before you publish"
          : headProblems(problems),
      );
      heading.classList.toggle("is-stop", !isNew && problems.length > 0);
      if (isNew) {
        const needs = listNeeds(desk);
        const key = JSON.stringify(["new", needs]);
        if (list.dataset.drawn !== key) {
          list.dataset.drawn = key;
          fill(
            list,
            needs.map(({ text, isDone }) =>
              h(
                "li",
                { class: isDone ? "is-done" : "is-open" },
                icon(isDone ? "check" : "info"),
                h("span", {}, text),
              ),
            ),
          );
        }
      } else drawProblems(desk, list, problems);
      list.hidden = !list.childElementCount;
      facts.hidden = isNew || total === 0;
      write(
        factWords,
        `${checked} of ${count(total, "1 fact", "{n} facts")} checked`,
      );
      checkThem.hidden = checked === total;
      drawAdvice(isNew, problems);
    },
  };

  function drawAdvice(isNew, problems) {
    const { pages, advice: rows } = desk.review;
    const linked = pages.length;
    const lines = isNew
      ? []
      : [
          ...rows,
          {
            code: "good",
            text: problems.length
              ? ""
              : `Nothing stops it. ${count(desk.review.words, "1 word", "{n} words")}, ${count(desk.review.minutes, "1 minute", "{n} minutes")} to read.`,
          },
          {
            code: "good",
            text: linked
              ? count(
                  linked,
                  "1 page in the shop linked",
                  "{n} pages in the shop linked",
                )
              : "",
          },
        ].filter(({ text }) => text);
    const key = JSON.stringify(lines);
    if (advice.dataset.drawn === key) return;
    advice.dataset.drawn = key;
    fill(
      advice,
      lines.map((row) =>
        h(
          "li",
          { class: row.code === "good" ? "is-done" : "is-open" },
          icon(row.code === "good" ? "check" : "info"),
          h("span", {}, row.text),
          row.code === "good" || row.code === "no_page"
            ? null
            : toolButton("Show it", () => desk.show(row)),
        ),
      ),
    );
    advice.hidden = !lines.length;
  }
}
