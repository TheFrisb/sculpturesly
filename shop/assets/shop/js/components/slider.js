import { picks } from "../core/picks.js";

const SETTLE_MS = 400;

export function slider(root, { signal }) {
  const track = root.querySelector("[data-slider-track]");
  const controls = [...root.querySelectorAll("[data-slider-controls]")];
  const count = root.querySelector("[data-slider-count]");
  const status = root.querySelector("[data-slider-status]");
  const steps = [...root.querySelectorAll("[data-slider-step]")];
  const zoom = root.querySelector("[data-slider-zoom]");
  const list = root.querySelector("[data-picks]");
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  const slides = [...track.children];
  const openers = slides.map((slide) =>
    slide.querySelector("[data-viewer-open]"),
  );
  let current = 0;
  let wanted = null;
  let settled = null;

  const endOf = () => track.scrollWidth - track.clientWidth;

  const leftOf = (index) =>
    Math.min(slides[index].offsetLeft - slides[0].offsetLeft, endOf());

  const nearest = () => {
    const left = track.scrollLeft;
    const away = slides.map((_, index) => Math.abs(leftOf(index) - left));
    const least = Math.min(...away);

    if (wanted !== null && away[wanted] - least < 2) return wanted;
    return left > 1 && endOf() - left < 2
      ? slides.length - 1
      : away.findIndex((distance) => distance - least < 2);
  };

  const announce = () => {
    if (status)
      status.textContent = `Photograph ${current + 1} of ${slides.length}`;
  };

  const render = () => {
    const end = endOf();
    const before = current;

    current = nearest();
    for (const control of controls) control.hidden = end < 2;
    if (count) count.textContent = `${current + 1} / ${slides.length}`;
    for (const step of steps) {
      const isBack = Number(step.dataset.sliderStep) < 0;
      step.setAttribute(
        "aria-disabled",
        String(isBack ? track.scrollLeft < 2 : track.scrollLeft >= end - 2),
      );
    }
    thumbnails?.mark(current);
    openers.forEach((opener, index) => {
      if (opener) opener.tabIndex = index === current ? 0 : -1;
    });
    if (before === current) return;
    clearTimeout(settled);
    settled = setTimeout(announce, SETTLE_MS);
  };

  const show = (index, behavior = "smooth") => {
    wanted = Math.max(0, Math.min(index, slides.length - 1));
    track.scrollTo({
      left: leftOf(wanted),
      behavior: calm.matches ? "instant" : behavior,
    });
    render();
  };

  const thumbnails = list
    ? picks(list, {
        signal,
        onPick: (index) =>
          show(index, Math.abs(index - current) > 1 ? "instant" : "smooth"),
      })
    : null;

  for (const step of steps) {
    step.addEventListener(
      "click",
      () => {
        if (step.getAttribute("aria-disabled") === "true") return;
        const visible = Math.floor(
          track.clientWidth / slides[0].getBoundingClientRect().width,
        );
        const from =
          visible > 1
            ? slides.findIndex(
                (_, index) => track.scrollLeft - leftOf(index) < 2,
              )
            : (wanted ?? current);
        show(from + Number(step.dataset.sliderStep) * Math.max(1, visible));
      },
      { signal },
    );
  }

  zoom?.addEventListener("click", () => openers[current].click(), { signal });

  if (thumbnails) {
    track.addEventListener(
      "keydown",
      (event) => {
        const next = {
          ArrowLeft: current - 1,
          ArrowRight: current + 1,
          Home: 0,
          End: slides.length - 1,
        }[event.key];

        if (!openers[next]) return;
        event.preventDefault();
        show(next, "instant");
        openers[current].focus({ preventScroll: true });
      },
      { signal },
    );
  }

  track.addEventListener("scroll", render, { passive: true, signal });
  for (const gesture of ["pointerdown", "wheel", "touchstart", "keydown"]) {
    track.addEventListener(gesture, () => (wanted = null), {
      passive: true,
      signal,
    });
  }

  const watcher = new ResizeObserver(render);

  watcher.observe(track);
  signal.addEventListener(
    "abort",
    () => {
      watcher.disconnect();
      clearTimeout(settled);
    },
    { once: true },
  );
}
