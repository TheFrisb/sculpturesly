import { askClash } from "./clash.js";
import { atStamp, stamp } from "./dates.js";
import { normalizeStory, readStory, sameStory, toDocument } from "./story.js";

const CHECK_AGAIN = 3000;
const RENEWED = new Set(["signed_out", "challenge"]);

/** Keeps this window, the other windows and the shop at one text, losing none. */
export function createWindows(desk) {
  let isAsking = false;
  let lastCheck = Date.now();

  const readMine = () => readStory(desk.editor.state.doc);
  const readTheirs = ({ data }) => normalizeStory(desk.editor.schema, data);
  const ask = () => desk.server.get(desk.url);
  const setAside = (data) =>
    desk.server.post(`${desk.url}aside/`, { data }).catch(() => null);
  const describeOther = ({ state }) =>
    `This window now shows the text saved in another window ${atStamp(state.saved_at ?? Date.now())}.`;

  function putText(data) {
    const { schema, state, view } = desk.editor;
    const { doc, tr } = state;
    const next = schema.nodeFromJSON(toDocument(data));
    const top = window.scrollY;

    tr.replaceWith(0, doc.content.size, next.content);
    for (const [name, value] of Object.entries(next.attrs))
      if (JSON.stringify(doc.attrs[name]) !== JSON.stringify(value))
        tr.setDocAttribute(name, value);
    view.dispatch(
      tr.setMeta("step", "the change of the text").setMeta("isLoad", true),
    );
    window.scrollTo({ top, behavior: "instant" });
  }

  function apply(answer, { isText = false, upTo } = {}) {
    const hasNewWords = upTo !== undefined && desk.saver.changes !== upTo;

    desk.learn(answer);
    if (isText && !hasNewWords) putText(answer.data);
    desk.saver.begin(answer, { data: readMine(), upTo });
    if (!hasNewWords) desk.keep.clear();
    desk.opening.loadCutout();
    desk.rows.refresh();
    desk.showStory();
    desk.events.emit("review");
  }

  function follow(answer) {
    const isNewer = answer.version !== desk.saver.version;
    const isOther = isNewer && !sameStory(readTheirs(answer), readMine());

    if (!isNewer && answer.state.kind === desk.story.kind) return;
    apply(answer, { isText: isOther });
    if (isOther) desk.notice({ key: "newer", text: describeOther(answer) });
  }

  /** Takes the newest text. While words here are unsent, asks which one to use. */
  async function askChoice() {
    if (isAsking) return;
    isAsking = true;
    try {
      const answer = await ask().catch(() => null);

      if (answer && desk.isDirty()) await settle(answer, readMine());
      else if (answer) follow(answer);
    } finally {
      isAsking = false;
    }
  }

  async function settle(answer, mine) {
    if (sameStory(mine, readTheirs(answer))) return apply(answer);
    const choice = await askClash(desk, { state: answer, mine });

    if (choice === "theirs") {
      await setAside(readMine());
      apply(answer, { isText: true });
      return desk.showLine(describeOther(answer));
    }
    if (choice !== "mine") return desk.drawSoon();
    desk.saver.release();
    await desk.saver.save({ isChosen: true });
    return desk.focusLast();
  }

  async function checkAgain() {
    if (Date.now() - lastCheck < CHECK_AGAIN || desk.saver.isBusy) return;
    lastCheck = Date.now();
    if (desk.isDirty()) {
      desk.saver.retry();
      return;
    }
    const answer = await ask().catch(({ kind }) => {
      if (RENEWED.has(kind)) desk.block(kind);
      return null;
    });
    if (!answer) return;
    desk.unblock();
    if (!desk.isDirty()) follow(answer);
  }

  async function bringBack() {
    const [newest, ...older] = await desk.keep.findLost();
    if (!newest) return false;
    const now = readMine();
    let mine = null;

    try {
      mine = readTheirs(newest);
    } catch {
      return false;
    }
    for (const { data, owner } of older) {
      if (!sameStory(data, now) && !sameStory(data, mine)) await setAside(data);
      desk.keep.clear(owner);
    }
    if (sameStory(mine, now)) {
      desk.keep.clear(newest.owner);
      return false;
    }
    desk.keep.clear();
    desk.keep.adopt(newest.owner);
    putText(mine);
    desk.saver.resume(newest);
    desk.notice({
      key: "back",
      text: `Your text from ${stamp(newest.at)} is back. It had not reached the shop.`,
      tone: "good",
    });
    desk.rows.refresh();
    await desk.saver.save({});
    return true;
  }

  return { apply, askChoice, checkAgain, bringBack };
}
