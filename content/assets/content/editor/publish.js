import { button, choice, field, fill, h, icon, put, setOff } from "./dom.js";
import {
  clock,
  isoClock,
  isoDay,
  longDay,
  moment,
  placeName,
  readMoment,
} from "./dates.js";
import { openDialog } from "./dialog.js";
import { drawProblems } from "./details/before.js";
import { createFacts, describeFacts } from "./facts.js";
import { headProblems, listProblems } from "./problems.js";
import { cut } from "./story.js";

const DAY = 24 * 60 * 60 * 1000;
const FIRST_TIME = "09:00";
const NOTE_LETTERS = 90;
const NOTHING = "There are no changes yet";
const DATES = [
  {
    value: "same",
    label: "Leave the date as it is",
    help: "A small correction",
  },
  {
    value: "new",
    label: "Updated, with today's date",
    help: "Something a reader should know has changed",
  },
];

/** Opens "Before you publish": what is to be fixed, when, and where it will show. */
export function openPublish(desk, { onclose } = {}) {
  const { story } = desk;
  const isPublic = story.kind === "public";
  const isScheduled = story.kind === "scheduled";
  const wasPublic = story.kind === "offline" || isPublic;
  const stopping = new AbortController();
  let isSending = false;
  const leave = () => dialog.close();

  const problems = h("ul", { class: "w-problems", role: "list" });
  const problemsHead = h("h3", {});
  const stops = h(
    "section",
    { class: "w-stop-box", "aria-label": "What stops the story" },
    h("div", { class: "w-stop-head" }, icon("stop"), problemsHead),
    problems,
  );
  const answer = h("p", {
    class: "w-stops w-answer",
    hidden: true,
    role: "alert",
  });
  const facts = createFacts(desk, { onleave: leave });
  const factsHead = h("h3", {}, "Facts in this story");
  const factWords = h("p", { class: "w-hint" });
  const factBox = h("section", {}, factsHead, factWords, facts.element);

  let when = isScheduled ? "day" : "now";
  const first = isScheduled
    ? new Date(story.published_at)
    : new Date(Date.now() + DAY);
  const dayInput = h("input", {
    type: "date",
    min: isoDay(),
    value: isoDay(first),
    oninput: draw,
  });
  const timeInput = h("input", {
    type: "time",
    value: isScheduled ? isoClock(first) : FIRST_TIME,
    oninput: draw,
  });
  const whenChoice = choice(
    "When",
    [
      { value: "now", label: "Now" },
      { value: "day", label: "On a day" },
    ],
    {
      value: when,
      onchange: (value) => {
        when = value;
        draw();
      },
    },
  );
  const timeNote = h("p", { class: "w-hint", hidden: true, role: "status" });
  const timeError = h("p", { class: "w-stops", hidden: true, role: "status" });
  const dayFields = h(
    "div",
    { class: "w-day-fields" },
    field("Day", dayInput, { name: "day" }),
    field("Time", timeInput, { name: "time" }),
    h("span", { class: "w-place" }, `in ${placeName()}`),
  );
  const whenBox = h(
    "section",
    { class: "w-fields" },
    whenChoice,
    dayFields,
    timeError,
    timeNote,
  );

  let date = "same";
  const note = h("input", {
    type: "text",
    maxlength: NOTE_LETTERS,
    oninput: draw,
  });
  const noteField = field("What has changed", note, {
    help: "A few words after the date, such as “wax once a year, not twice”.",
    name: "note",
  });
  const dateBox = h(
    "section",
    { class: "w-fields" },
    choice("Date that readers see", DATES, {
      value: date,
      onchange: (value) => {
        date = value;
        draw();
        if (value === "new") note.focus();
      },
    }),
    noteField,
  );
  const outcome = h("p", { class: "w-outcome" });
  const send = button("Publish now", publish, { class: "w-button is-main" });
  const back = button("Back to the story", leave);
  const dialog = openDialog({
    title: "Before you publish",
    name: "is-publish",
    body: [
      answer,
      stops,
      factBox,
      isPublic ? dateBox : wasPublic ? null : whenBox,
      outcome,
    ],
    foot: [back, send],
    onclose() {
      stopping.abort();
      onclose?.();
    },
  });

  dialog.addEventListener("w:off", (event) => {
    if (event.target !== send) return;
    event.stopPropagation();
    const target =
      problems.querySelector("button") ??
      (timeError.hidden ? null : dayInput) ??
      send;
    target.focus();
    desk.say(send.title);
  });

  function readWhen() {
    if (isPublic || wasPublic || when === "now") return { time: null };
    const chosen = readMoment(dayInput.value, timeInput.value);
    if (!chosen) return { error: "Choose a day and a time." };
    if (chosen.time.getTime() <= Date.now())
      return { error: "This time has passed. Choose a later one, or “Now”." };
    return chosen;
  }

  function draw() {
    const rows = listProblems(desk);
    const chosen = readWhen();
    const { total, checked } = describeFacts(desk);
    const hasNothing = isPublic && !desk.hasChanges();
    const other = chosen.time
      ? desk.state.scheduled.find(
          ({ published_at: at }) =>
            Math.abs(new Date(at) - chosen.time) < 60000,
        )
      : null;

    stops.hidden = !rows.length;
    problemsHead.textContent = headProblems(rows);
    drawProblems(desk, problems, rows, { onleave: leave });
    factBox.hidden = !total;
    factWords.textContent = `${checked} of ${total} checked`;
    facts.draw();
    dayFields.hidden = when === "now";
    timeError.textContent = chosen.error ?? "";
    timeError.hidden = !chosen.error;
    timeNote.textContent = [
      chosen.isMoved
        ? `The clocks change that night. The story goes public at ${clock(chosen.time)}.`
        : "",
      other ? `“${other.title}” goes public at the same time.` : "",
    ]
      .filter(Boolean)
      .join(" ");
    timeNote.hidden = !timeNote.textContent;
    noteField.hidden = date === "same";
    send.textContent = isSending ? "Publishing" : nameButton(chosen);
    put(send, "aria-busy", isSending ? "true" : null);
    outcome.textContent = hasNothing ? `${NOTHING}.` : describeOutcome(chosen);
    setOff(
      send,
      isSending
        ? "Publishing"
        : !desk.isOnline()
          ? "Needs a connection"
          : rows.length
            ? headProblems(rows)
            : chosen.error
              ? chosen.error
              : hasNothing
                ? NOTHING
                : "",
    );
  }

  function nameButton({ time }) {
    if (isPublic) return "Publish the changes now";
    if (!time) return "Publish now";
    const hasYear = time.getFullYear() !== new Date().getFullYear();
    return `Schedule for ${longDay(time, { hasYear })}, ${clock(time)}`;
  }

  function describeOutcome({ time }) {
    if (wasPublic) return "The story keeps its place in the Journal.";
    const elsewhere = desk.listPlaces().join(" and on ");
    const topic = desk.topic?.name;
    const places = topic ? `in the Journal and in ${topic}` : "in the Journal";
    return [
      time
        ? `On its day it will be the first story ${places}.`
        : `It will be the first story ${places}.`,
      elsewhere ? `It will also show on ${elsewhere}.` : "",
    ]
      .filter(Boolean)
      .join(" ");
  }

  async function publish() {
    const chosen = readWhen();
    if (isSending) return;
    isSending = true;
    answer.hidden = true;
    draw();
    const result = await desk.publish({
      publish_at: chosen.time?.toISOString() ?? null,
      update_note:
        isPublic && date === "new" ? cut(note.value.trim(), NOTE_LETTERS) : "",
    });
    isSending = false;
    if (result.isDone) {
      dialog.close();
      desk.showOutcome({ wasPublic: isPublic });
      return;
    }
    draw();
    if (result.isClash) return dialog.close();
    fill(answer, result.text);
    answer.hidden = false;
    if (result.canRetry) send.textContent = "Try again";
    answer.scrollIntoView({ block: "nearest" });
    return undefined;
  }

  desk.events.on("review doc photos", draw, stopping);
  draw();
  return dialog;
}

/** Says when a scheduled story goes public. */
export function describeSchedule(story) {
  return `Goes public on ${moment(story.published_at)}. You can change it until then.`;
}
