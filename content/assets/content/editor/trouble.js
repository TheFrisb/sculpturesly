import { clock } from "./dates.js";
import { device } from "./dom.js";

const STOPPED = new Set(["offline", "signed_out", "challenge"]);
const SILENT = "The shop does not answer.";
const CHANGED = "story_changed_elsewhere";

/** Says what keeps the story from reaching the shop, and what to do about it. */
export function createTrouble(desk) {
  let blocked = "";
  let isWarned = false;
  const copy = { label: "Copy the text", run: copyText };
  const kept = `Your text is kept on this ${device}`;

  const isOnline = () => navigator.onLine && blocked !== "offline";

  function block(kind) {
    if (blocked === kind) return;
    blocked = kind;
    showTrouble(kind);
    desk.drawSoon();
  }

  function unblock() {
    if (!blocked) return;
    blocked = "";
    desk.notices.hide("trouble");
    desk.photos.tick();
    desk.drawSoon();
  }

  async function attempt(run) {
    try {
      const answer = await run();
      unblock();
      desk.notices.hide("failed");
      return answer;
    } catch (error) {
      if (!error.kind) throw error;
      if (STOPPED.has(error.kind)) block(error.kind);
      else desk.notice({ key: "failed", text: explain(error), tone: "stop" });
      if (error.code === CHANGED) desk.askChoice();
      return null;
    }
  }

  function explain({ code, kind, text }) {
    if (code === CHANGED)
      return "The story has changed meanwhile. Look at it, then try again.";
    return kind === "refused" ? text : `${SILENT} Try again.`;
  }

  function showTrouble(kind) {
    const values = { offline, signed_out: signedOut, challenge }[kind]();

    desk.notice({ key: "trouble", tone: "stop", canClose: false, ...values });
  }

  const offline = () =>
    desk.keep.isAble
      ? {
          title: "No connection",
          text: `Keep writing. ${kept} and sent when the connection is back.`,
        }
      : {
          title: "No connection",
          text: "This browser keeps no copy of your text. Leave this page open until the connection is back, or copy the text.",
          buttons: [copy],
          isUrgent: true,
        };

  const signedOut = () => ({
    title: "You are signed out",
    text: `${kept}. Sign in in a new tab, then come back. The story then saves by itself.`,
    buttons: [openInTab("Sign in in a new tab", desk.urls.sign_in)],
  });

  const challenge = () => ({
    title: "The security check is due again",
    text: `It comes once a day. ${kept}. Pass the check in a new tab, then come back.`,
    buttons: [openInTab("Open the check in a new tab", location.href)],
  });

  const openInTab = (label, address) => ({
    label,
    isMain: true,
    run: () => window.open(address, "_blank"),
  });

  function showSaving(status) {
    const { kind, isAgain, savedAt, text } = status;

    if (STOPPED.has(kind)) block(kind);
    if (kind === "clash") desk.askChoice();
    if (kind === "slow")
      desk.notice({
        key: "slow",
        text: `Saving takes longer than usual. ${kept}.`,
        isSpoken: false,
      });
    if (kind === "failed")
      desk.notice({
        key: "slow",
        text: `${SILENT} ${kept} and sent when it does.`,
        buttons: [{ label: "Try again", run: () => desk.saver.retry() }],
        tone: "stop",
      });
    if (kind === "broken")
      desk.notice({
        key: "broken",
        title: "The shop did not take this text",
        text: `${text ? `${text} ` : ""}It is kept on this ${device}. Copy it, then load the page again.`,
        buttons: [copy],
        tone: "stop",
        canClose: false,
      });
    if (kind === "saved") {
      unblock();
      desk.notices.hide("slow");
      desk.notices.hide("broken");
      if (isAgain && savedAt)
        desk.say(`Connected again. Saved at ${clock(savedAt)}.`);
    }
    desk.drawSoon();
  }

  function warnNoCopy() {
    if (isWarned) return;
    isWarned = true;
    desk.notice({
      key: "copy",
      text: "This browser keeps no copy of your text. It is safe once “Saved” stands at the top.",
    });
  }

  async function copyText() {
    const lines = [desk.get("title"), desk.get("standfirst")];

    desk.editor.state.doc.forEach((node) =>
      lines.push(node.textBetween(0, node.content.size, "\n", " ")),
    );
    try {
      await navigator.clipboard.writeText(lines.filter(Boolean).join("\n\n"));
      desk.say("The text is copied");
    } catch {
      desk.say("The text could not be copied");
    }
  }

  return {
    attempt,
    block,
    unblock,
    isOnline,
    isOffline: () => !isOnline(),
    isBlocked: () => blocked !== "",
    showSaving,
    warnNoCopy,
    explainOffline() {
      desk.say("Needs a connection");
      showTrouble("offline");
    },
  };
}
