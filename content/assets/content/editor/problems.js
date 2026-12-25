import { count } from "./dom.js";

const BUTTONS = {
  no_title: "Write it",
  no_answer: "Write it",
  no_text: "Write it",
  no_address: "Write it",
  no_topic: "Choose one",
  no_piece: "Choose one",
  gaps: "Show the first",
  address_taken: "Change it",
  open_facts: "Check them",
};
const NEEDS = [
  ["no_title", "A title"],
  ["no_answer", "An answer"],
  ["no_text", "Some text"],
  ["no_topic", "A topic"],
];

export const buttonOf = ({ code }) => BUTTONS[code] ?? "Show it";

export const headProblems = (problems) =>
  count(problems.length, "One thing to fix first", "{n} things to fix first");

/** Lists what keeps the story from being published. */
export function listProblems(desk) {
  const waiting = desk.photos.countWaiting();
  const problems = [...desk.review.problems];

  if (waiting)
    problems.push({
      code: "sending",
      text: count(
        waiting,
        "1 photo is still being sent.",
        "{n} photos are still being sent.",
      ),
      field: null,
    });
  return problems;
}

/** Says whether a story has only just been started. */
export function isNewStory(desk) {
  return (
    desk.story.kind === "draft" &&
    !desk.story.has_changes &&
    desk.review.words < 40 &&
    !desk.get("standfirst").trim()
  );
}

/** Lists what a story needs, with a tick at what is there. */
export function listNeeds(desk) {
  const open = new Set(desk.review.problems.map(({ code }) => code));

  return [
    ...NEEDS.map(([code, text]) => ({
      text,
      isDone: !open.has(code),
      problem: { code, field: code.replace(/^no_/, "") },
    })),
    {
      text: "A description for each picture",
      isDone: ![...open].some((code) => /description|photo|piece/.test(code)),
    },
    { text: "Every fact checked", isDone: !open.has("open_facts") },
  ];
}
