import {
  button,
  count,
  h,
  icon,
  isSmall,
  isWide,
  put,
  setOff,
  sign,
  write,
} from "./dom.js";
import { clock, day, isToday, moment, shortDay } from "./dates.js";
import { keyOf } from "./commands.js";

const TROUBLE = new Set([
  "failed",
  "offline",
  "signed_out",
  "challenge",
  "broken",
]);

const STATES = {
  draft: "Draft",
  scheduled: "Scheduled",
  public: "Public",
  offline: "Offline",
  deleted: "Deleted",
};

function describeState(story) {
  const { kind } = story;

  if (!isWide.matches) return STATES[kind];
  if (kind === "public") return `Public since ${day(story.published_at)}`;
  if (kind === "scheduled")
    return `Goes public on ${moment(story.published_at)}`;
  if (kind === "offline")
    return `Draft, offline since ${day(story.offline_at)}`;
  return STATES[kind];
}

function describeSaving(status, { photos = 0, canKeep = true } = {}) {
  const { kind, savedAt } = status;
  const since = savedAt ? ` since ${clock(savedAt)}` : "";

  if (kind === "saving") return "Saving";
  if (kind === "slow") return "Still saving";
  if (kind === "clash") return "Not saved";
  if (TROUBLE.has(kind)) return `Not saved${since}`;
  if (!canKeep) return "Not saved yet";
  if (photos) return count(photos, "Sending 1 photo", "Sending {n} photos");
  if (!savedAt) return "";
  if (isToday(savedAt)) return `Saved at ${clock(savedAt)}`;
  return isWide.matches
    ? `Saved on ${shortDay(savedAt)}, ${clock(savedAt)}`
    : `Saved ${shortDay(savedAt)}`;
}

/** Draws the bar: the way back, the title, who can see it, what is saved, the two buttons. */
export function createBar(desk) {
  const back = h(
    "a",
    {
      class: "w-back",
      href: desk.urls.list,
      "aria-label": "Journal stories",
    },
    icon("back"),
    h("span", {}, "Journal stories"),
  );
  const title = h("h1", { class: "w-title", id: "w-title" });
  const chip = h("span", { class: "w-chip" });
  const status = h("p", {
    class: "w-status",
    role: "status",
    "aria-live": "off",
    tabindex: "0",
  });
  const choose = button("Choose a text", () => desk.askChoice(), {
    class: "w-button is-small is-danger",
    hidden: true,
  });
  const undo = sign("undo", "Undo", () => desk.undo(), {
    "data-title": `Undo (${keyOf("Z")})`,
  });
  const redo = sign("redo", "Redo", () => desk.redo(), {
    "data-title": `Redo (${keyOf("Shift+Z")})`,
  });
  const preview = button("Preview", () => desk.openPreview(), {
    class: "w-button w-preview-button",
  });
  const publish = button("Publish", () => desk.openPublish(), {
    class: "w-button is-main",
  });
  const element = h(
    "header",
    { class: "w-bar", "data-area": "" },
    back,
    h("div", { class: "w-heading" }, title, chip),
    h("span", { class: "w-saving" }, status, choose),
    h("span", { class: "w-spring" }),
    h("span", { class: "w-steps" }, undo, redo),
    preview,
    publish,
  );

  return {
    element,
    back,
    draw() {
      const { story, saver } = desk;
      const { kind } = story;
      const isOff = desk.isOffline();
      const words = desk.get("title").trim() || "Story without a title";

      const tab = `${words}${kind === "public" ? "" : ", draft"} · Journal stories`;

      write(title, words);
      if (document.title !== tab) document.title = tab;
      write(chip, describeState(story));
      chip.dataset.kind = kind;
      write(
        status,
        describeSaving(saver.status, {
          photos: desk.photos.countWaiting(),
          canKeep: desk.keep.isAble || !desk.isDirty(),
        }),
      );
      status.classList.toggle(
        "is-stop",
        TROUBLE.has(saver.status.kind) || saver.status.kind === "clash",
      );
      choose.hidden = saver.status.kind !== "clash";
      setOff(undo, desk.steps.canUndo() ? "" : "Nothing to undo");
      setOff(redo, desk.steps.canRedo() ? "" : "Nothing to redo");
      setOff(preview, isOff ? "Needs a connection" : "");
      write(
        publish,
        kind === "public" && !isSmall.matches ? "Publish changes" : "Publish",
      );
      setOff(
        publish,
        isOff
          ? "Needs a connection"
          : kind === "deleted"
            ? "Restore the story first"
            : "",
      );
      put(element, "data-kind", kind);
    },
  };
}
