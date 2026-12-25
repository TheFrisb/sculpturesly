import { capture } from "../core/analytics.js";
import { readJson } from "../core/json.js";

const READING_SECONDS = 30;
const MIDDLE_BUTTON = 1;

export function story(element, { signal }) {
  const properties = readJson("story");

  const follow = (event) => {
    const link = event.target.closest("a[data-story-link]");
    if (!link || event.button > MIDDLE_BUTTON) return;
    capture("story_link_followed", {
      ...properties,
      target: link.dataset.storyLink,
      placement: link.closest("[data-placement]").dataset.placement,
    });
  };
  document.addEventListener("click", follow, { signal });
  document.addEventListener("auxclick", follow, { signal });

  let seconds = 0;
  let hasReachedEnd = false;
  const observer = new IntersectionObserver((entries) => {
    hasReachedEnd ||= entries.some((entry) => entry.isIntersecting);
  });
  observer.observe(element.querySelector("[data-story-end]"));
  const timer = window.setInterval(() => {
    if (isInFront()) seconds += 1;
    if (!hasReachedEnd || seconds < READING_SECONDS) return;
    capture("story_read", properties);
    stop();
  }, 1000);
  const stop = () => {
    window.clearInterval(timer);
    observer.disconnect();
  };
  signal.addEventListener("abort", stop);
}

function isInFront() {
  return (
    document.visibilityState === "visible" &&
    !document.querySelector("dialog[open]")
  );
}
