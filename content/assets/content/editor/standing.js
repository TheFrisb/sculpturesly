import { atStamp, clock, day } from "./dates.js";
import { count } from "./dom.js";
import { describeSchedule } from "./publish.js";

const WEEKS = 14 * 24 * 60 * 60 * 1000;
const GONE = new Set(["dead_link", "no_piece"]);

/** Says who can see the story, and what has just happened to it. */
export function createStanding(desk) {
  function goTo(row) {
    row.focus();
    row.scrollIntoView({ block: "nearest" });
  }

  const showLine = (text, buttons = []) =>
    goTo(
      desk.notice({
        key: "outcome",
        text,
        buttons,
        tone: "good",
        isSpoken: false,
      }),
    );

  let isDeletedHere = false;

  async function restore() {
    if (!(await desk.act("undelete"))) return;
    isDeletedHere = false;
    showLine("The story is a draft again.");
  }

  const undoAll = { label: "Undo all changes", run: () => desk.undoAll() };
  const takeOff = {
    label: "Take it off the schedule",
    run: () => desk.undoPublishing("The story is a draft again."),
  };

  function describeStanding() {
    const { story } = desk;
    const { kind, has_changes: hasChanges } = story;

    if (kind === "deleted")
      return isDeletedHere
        ? {
            text: "Draft deleted.",
            buttons: [{ label: "Undo", run: restore }],
            tone: "good",
          }
        : {
            text: `This story was deleted ${atStamp(story.deleted_at)}.`,
            buttons: [{ label: "Restore", run: restore }],
            tone: "stop",
          };
    if (kind === "public" && hasChanges)
      return {
        title: "You are changing a public story",
        text: `Readers see the version of ${day(story.public_version_at ?? story.published_at)} until you publish the changes.`,
        buttons: [undoAll],
      };
    if (kind !== "scheduled") return null;
    return hasChanges
      ? {
          text: `On ${day(story.published_at)} the story goes public as it was when you scheduled it. Your later changes wait.`,
          buttons: [
            { label: "Schedule it with the changes", run: scheduleAgain },
            undoAll,
          ],
        }
      : { text: describeSchedule(story), buttons: [takeOff] };
  }

  async function scheduleAgain() {
    const result = await desk.publish({
      publish_at: desk.story.published_at,
      update_note: "",
    });

    if (result.isDone) showOutcome({ wasPublic: false });
    else desk.openPublish();
  }

  function showStory() {
    const standing = describeStanding();

    if (!standing) return desk.notices.hide("story");
    if (desk.story.kind === "deleted") desk.notices.hide("outcome");
    return desk.notice({
      key: "story",
      canClose: false,
      isSpoken: false,
      ...standing,
    });
  }

  function showOutcome({ wasPublic }) {
    const { story } = desk;
    const time = clock(Date.now());
    const open = {
      label: "Open the story",
      run: () => window.open(story.path, "_blank", "noopener"),
    };
    const undo = {
      label: "Undo",
      run: () =>
        desk.undoPublishing(
          wasPublic
            ? () =>
                `Readers see the version of ${day(desk.story.public_version_at)} again.`
            : "The story is a draft again.",
        ),
    };

    if (story.kind === "scheduled") {
      desk.notices.hide("outcome");
      goTo(showStory());
      return;
    }
    showLine(
      wasPublic
        ? `The changes are public since ${time}.`
        : `Published at ${time}.`,
      story.can_undo ? [open, undo] : [open],
    );
  }

  function showDeleted() {
    isDeletedHere = true;
    desk.notices.hide("outcome");
    goTo(showStory());
  }

  function showArrival(note) {
    const { story, review } = desk;
    const { kind, saved_at: savedAt } = story;
    const isOld = savedAt && Date.now() - new Date(savedAt) > WEEKS;
    const changed = review.problems.filter(({ code }) => GONE.has(code));

    if (note) desk.notice({ key: "arrival", text: note, tone: "good" });
    if (kind !== "draft" || !isOld || !changed.length) return;
    desk.notice({
      key: "changed",
      text: `${count(changed.length, "1 place in this story has", "{n} places in this story have")} changed since ${day(savedAt)}.`,
      buttons: [{ label: "Show the first", run: () => desk.show(changed[0]) }],
    });
  }

  return { showLine, showStory, showOutcome, showDeleted, showArrival };
}
