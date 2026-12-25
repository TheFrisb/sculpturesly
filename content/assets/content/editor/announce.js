import { h } from "./dom.js";

const QUIET = 1000;
const SETTLE = 100;

/** Speaks to a screen reader: in turn, or at once when it is urgent. */
export function createVoice() {
  const polite = h("p", { "aria-live": "polite", "data-voice": "waits" });
  const urgent = h("p", {
    "aria-live": "assertive",
    "data-voice": "interrupts",
  });
  const box = h("div", { class: "w-spoken" }, polite, urgent);
  let waiting = "";
  let timer = 0;

  const comeWithinReach = () => {
    const windows = document.querySelectorAll("dialog[open]");
    const place = [...windows].at(-1) ?? document.body;

    if (box.parentElement !== place) place.append(box);
  };
  const write = (line, words) => {
    comeWithinReach();
    line.textContent = "";
    if (words) setTimeout(() => (line.textContent = words), SETTLE);
  };
  const speak = () => {
    write(polite, waiting);
    waiting = "";
  };
  const wait = () => {
    clearTimeout(timer);
    if (waiting) timer = setTimeout(speak, QUIET);
  };

  document.addEventListener("keydown", wait, true);
  document.addEventListener("input", wait, true);
  document.body.append(box);

  return {
    say(words) {
      waiting = words;
      comeWithinReach();
      wait();
    },
    interrupt: (words) => write(urgent, words),
  };
}
