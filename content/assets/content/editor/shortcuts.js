import { clock } from "./dates.js";
import { isMac } from "./dom.js";
import { showKeys } from "./keys.js";

const CONTROLS = "a[href], button, select, input, textarea";

/** Listens to the keys that work everywhere on the page. */
export function listenToKeys(desk) {
  const commands = {
    s: save,
    "/": showKeys,
    z: ({ shiftKey }) => (shiftKey ? desk.redo() : desk.undo()),
    ...(isMac ? {} : { y: () => desk.redo() }),
  };

  function press(event) {
    const isCommand = isMac ? event.metaKey : event.ctrlKey;

    if (document.querySelector("dialog[open]:not(.is-details)")) return;
    if (event.key === "F6" && !document.querySelector("dialog[open]")) {
      event.preventDefault();
      goToArea(event.shiftKey ? -1 : 1);
      return;
    }
    const run = isCommand && !event.altKey && commands[event.key.toLowerCase()];
    if (!run) return;
    event.preventDefault();
    event.stopPropagation();
    run(event);
  }

  async function save() {
    const isSaved = await desk.flush();
    const { savedAt } = desk.saver.status;

    desk.say(
      isSaved ? `Saved at ${clock(savedAt ?? Date.now())}` : "Not saved yet",
    );
  }

  function goToArea(step) {
    const areas = [...document.querySelectorAll("[data-area]")].filter((area) =>
      area.checkVisibility(),
    );
    const at = areas.findIndex((area) => area.contains(document.activeElement));
    const area = areas.at(at < 0 && step < 0 ? -1 : (at + step) % areas.length);

    if (area === desk.shell.area) {
      desk.start();
      desk.focusStory();
    } else
      [...area.querySelectorAll(CONTROLS)]
        .find((control) => control.tabIndex >= 0 && control.checkVisibility())
        ?.focus();
  }

  document.addEventListener("keydown", press, true);
}
