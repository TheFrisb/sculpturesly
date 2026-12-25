import { delegate } from "../core/events.js";

const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)");
const CHOSEN = '[aria-current], [aria-pressed="true"]';
const STEP = 0.75;
const SLACK = 8;

export function pictures(root, { signal }) {
  const row = root.querySelector("ul");
  const findChosen = () => row.querySelector(CHOSEN)?.parentElement;
  let chosen = findChosen();

  const slide = (left) => {
    row.scrollBy({
      left,
      behavior: REDUCED_MOTION.matches ? "instant" : "smooth",
    });
  };

  const syncSteps = () => {
    const [back, next] = root.querySelectorAll("[data-pictures-step]");
    const last = row.lastElementChild;
    const end = last.offsetLeft + last.offsetWidth;
    back.hidden = row.scrollLeft < SLACK;
    next.hidden = row.scrollLeft + row.clientWidth > end - SLACK;
  };

  const showChosen = () => {
    const before = chosen;
    chosen = findChosen();
    if (!chosen || chosen === before) return;
    const box = chosen.getBoundingClientRect();
    const frame = row.getBoundingClientRect();
    if (box.left >= frame.left && box.right <= frame.right) return;
    slide(box.left - frame.left - (frame.width - box.width) / 2);
  };

  delegate(
    root,
    "click",
    "[data-pictures-step]",
    (_event, button) => {
      slide(Number(button.dataset.picturesStep) * row.clientWidth * STEP);
    },
    { signal },
  );

  delegate(
    root,
    "keydown",
    '[role="button"]',
    (event, link) => {
      if (event.key !== " ") return;
      event.preventDefault();
      if (!event.repeat) link.click();
    },
    { signal },
  );

  row.addEventListener(
    "focusin",
    ({ target }) => {
      if (!target.matches(":focus-visible")) return;
      target.scrollIntoView({ block: "nearest", inline: "nearest" });
    },
    { signal },
  );

  document.addEventListener(
    "htmx:after:swap",
    () => {
      if (!root.isConnected) return;
      showChosen();
      syncSteps();
    },
    { signal },
  );

  row.addEventListener("scroll", syncSteps, { passive: true, signal });
  window.addEventListener("resize", syncSteps, { signal });
  syncSteps();
}
