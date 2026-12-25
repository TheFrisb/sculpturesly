import { ask } from "./dialog.js";

const STOPPED = new Set(["offline", "signed_out", "challenge"]);
const UNSURE = new Set(["silent", "offline"]);
const NEW_TEXT = new Set(["undo", "discard", "restore", "undelete", "confirm"]);

/** Does what changes who can see the story: publishing it, and each way back. */
export function createActions(desk) {
  const underWay = new Set();
  const post = (action, values) =>
    desk.server.post(`${desk.url}${action}/`, {
      version: desk.saver.version,
      window: desk.keep.name,
      ...values,
    });

  /** Asks the shop for one step. A second press while it is under way does nothing. */
  async function act(action, values = {}) {
    if (underWay.has(action)) return false;
    underWay.add(action);
    try {
      return await desk.attempt(() =>
        desk.saver.during(async (upTo) => {
          const answer = await post(action, values).catch(findDone);

          desk.apply(answer, { isText: NEW_TEXT.has(action), upTo });
          return true;
        }),
      );
    } finally {
      underWay.delete(action);
    }
  }

  const askShop = () => desk.server.get(desk.url).catch(() => null);

  /** Returns the story when the shop took a step although its answer got lost. */
  async function findDone(error) {
    const known = UNSURE.has(error.kind) ? await askShop() : null;
    const isDone =
      known &&
      (known.version !== desk.saver.version ||
        known.state.kind !== desk.story.kind);

    if (isDone) return known;
    throw error;
  }

  async function flush() {
    await desk.saver.save({});
    return !desk.isDirty();
  }

  /** Sends the last words before a step that would take their place. */
  async function isSent() {
    if (await flush()) return true;
    if (desk.saver.isHeld) desk.askChoice();
    else
      desk.notice({
        key: "failed",
        text: "Your last words have not reached the shop yet. Try again once they are saved.",
        tone: "stop",
      });
    return false;
  }

  async function publish(values) {
    if (!(await flush())) {
      if (desk.saver.isHeld) {
        desk.askChoice();
        return { isClash: true };
      }
      return {
        text: "Not published. The shop did not answer. Your text is kept here.",
        canRetry: true,
      };
    }
    return desk.saver.during(async (upTo) => {
      try {
        desk.apply(await post("publish", values), { upTo });
        return { isDone: true };
      } catch (error) {
        return explain(error, upTo);
      }
    });
  }

  async function explain(error, upTo) {
    if (error.code === "story_changed_elsewhere") {
      desk.askChoice();
      return { isClash: true };
    }
    if (error.problems?.length) desk.learnReview({ problems: error.problems });
    if (error.kind === "refused")
      return {
        text: `Not published. ${error.problems[0]?.text ?? error.text} Your text is saved.`,
      };
    const known = await askShop();
    if (known && isPublished(known)) {
      desk.apply(known, { upTo });
      return { isDone: true };
    }
    if (STOPPED.has(error.kind)) desk.block(error.kind);
    return {
      text: "Not published. The shop did not answer. Your text is saved.",
      canRetry: true,
    };
  }

  /** Says whether the shop published the text although its answer got lost. */
  function isPublished({ state }) {
    const { kind, has_changes: hadChanges } = desk.story;

    return state.kind !== kind || (hadChanges && !state.has_changes);
  }

  async function undoPublishing(words) {
    if (!(await act("undo"))) return;
    desk.showLine(typeof words === "function" ? words() : words);
  }

  async function undoAll() {
    const isSure = await ask({
      title: "Undo all changes?",
      text: "The text is again the one that readers see. Your changes stay under Versions.",
      buttons: [
        { label: "Keep the changes", value: false },
        { label: "Undo all changes", value: true, isDanger: true },
      ],
    });
    if (!isSure || !(await isSent())) return;
    if (await act("discard"))
      desk.showLine("The text is again the one that readers see.");
  }

  async function restore(versionId) {
    if (!(await isSent())) return;
    if (await act("restore", { version_id: versionId }))
      desk.showLine(
        "The old text is back. Readers see nothing new until you publish.",
      );
  }

  async function confirm() {
    return (await isSent()) && act("confirm");
  }

  async function takeOffline(replacement) {
    if (!(await isSent())) return;
    if (await act("offline", { replaced_by: replacement?.id ?? null }))
      desk.showLine("The story is offline. Its text stays here as a draft.");
  }

  async function deleteDraft() {
    if (await act("delete")) desk.showDeleted();
  }

  return {
    act,
    flush,
    publish,
    undoPublishing,
    undoAll,
    restore,
    confirm,
    takeOffline,
    deleteDraft,
  };
}
