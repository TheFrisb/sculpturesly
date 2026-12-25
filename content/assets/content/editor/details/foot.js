import { button, count, h } from "../dom.js";
import { ask } from "../dialog.js";
import { pick } from "../finder.js";
import { toolButton } from "../views/part.js";

/** Shows what can be done with the whole story: a file, offline, deleted. */
export function createFoot(desk) {
  const offline = button("Take it offline", takeOffline, {
    class: "w-button is-danger",
  });
  const remove = button("Delete the draft", removeDraft, {
    class: "w-button is-danger",
  });
  const file = h(
    "a",
    { class: "w-button", href: desk.urls.export, download: "" },
    "Save as a file",
  );
  const element = h(
    "section",
    { class: "w-group-box w-foot-box", "aria-label": "This story" },
    file,
    offline,
    remove,
  );

  const listPlaces = () =>
    new Intl.ListFormat("en-GB").format(["every list", ...desk.listPlaces()]);

  function describeLinks() {
    const linked = desk.state.linked_from;

    return linked
      ? count(linked, "1 story links to it.", "{n} stories link to it.")
      : "No story links to it.";
  }

  function describeReplacement(card) {
    if (!card) return "";
    return card.url
      ? card.name
      : `${card.name}. It is not public yet. Until then the address says that the story is gone.`;
  }

  async function takeOffline() {
    let replacement = null;
    const chosen = h("p", { class: "w-hint" });
    const choose = toolButton("Choose a story", async () => {
      replacement = await pick(desk, {
        title: "Story that takes its place",
        kinds: ["story"],
      });
      chosen.textContent = describeReplacement(replacement);
    });
    const answer = await ask({
      title: "Take this story offline?",
      text: `It leaves ${listPlaces()}. ${describeLinks()} The text stays here as a draft.`,
      body: h(
        "div",
        { class: "w-field" },
        h("p", { class: "w-label" }, "Story that takes its place"),
        h(
          "p",
          { class: "w-help" },
          "The address then leads there. Without one it says that the story is gone.",
        ),
        chosen,
        choose,
      ),
      buttons: [
        { label: "Keep it public", value: false },
        { label: "Take it offline", value: true, isDanger: true },
      ],
    });
    if (answer) await desk.takeOffline(replacement);
  }

  async function removeDraft() {
    const title = desk.get("title") || "Story without a title";
    const answer = await ask({
      title: `Delete “${title}”?`,
      text: "It stays under “Deleted” for 30 days, then it is gone for good.",
      buttons: [
        { label: "Keep the draft", value: false },
        { label: "Delete the draft", value: true, isDanger: true },
      ],
    });
    if (answer) await desk.deleteDraft();
  }

  return {
    element,
    draw() {
      const { kind } = desk.story;
      offline.hidden = kind !== "public";
      remove.hidden = !["draft", "offline"].includes(kind);
    },
  };
}
