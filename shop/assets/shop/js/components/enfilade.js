const ROOMS = window.matchMedia(
  "(min-width: 64rem) and (min-aspect-ratio: 8/5) and (min-height: 37.5rem)",
);
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)");
const DURATION = 520;
const QUIET = 90;
const SURGE = 20;
const LINE = 16;

const ease = (progress) => 1 - (1 - progress) ** 4;

export function enfilade(element, { signal }) {
  const root = document.documentElement;
  let frame = 0;
  let goal = 0;
  let busyUntil = 0;
  let lastTime = 0;
  let lastDelta = 0;

  const stops = () => {
    const offset = parseFloat(getComputedStyle(root).scrollPaddingTop) || 0;
    const end = root.scrollHeight - window.innerHeight;
    const rooms = [...element.querySelectorAll("[data-room]")].map((room) =>
      Math.min(
        Math.round(room.getBoundingClientRect().top + window.scrollY - offset),
        end,
      ),
    );
    return [
      ...rooms,
      Math.min(rooms.at(-1) + window.innerHeight - offset, end),
    ];
  };

  const settle = () => {
    cancelAnimationFrame(frame);
    frame = 0;
    root.style.scrollSnapType = "";
    root.style.scrollBehavior = "";
  };

  const glide = (from, to) => {
    const started = performance.now();
    root.style.scrollSnapType = "none";
    root.style.scrollBehavior = "auto";
    const step = (now) => {
      const progress = Math.min((now - started) / DURATION, 1);
      window.scrollTo(0, from + (to - from) * ease(progress));
      if (progress < 1) {
        frame = requestAnimationFrame(step);
      } else {
        settle();
      }
    };
    frame = requestAnimationFrame(step);
  };

  const turn = (event) => {
    if (!ROOMS.matches || event.ctrlKey || root.hasAttribute("data-locked")) {
      return;
    }
    if (Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;

    const delta =
      event.deltaMode === WheelEvent.DOM_DELTA_PIXEL
        ? event.deltaY
        : event.deltaY * LINE;
    const all = stops();
    const position = frame ? goal : window.scrollY;
    if (position > all.at(-1) + 1) return;

    const distances = all.map((stop) => Math.abs(stop - position));
    const here = distances.indexOf(Math.min(...distances));
    const next = all[here + Math.sign(delta)];
    if (next === undefined && !frame) return;
    event.preventDefault();

    const fresh =
      event.timeStamp - lastTime > QUIET ||
      Math.abs(delta) > Math.abs(lastDelta) + SURGE;
    lastTime = event.timeStamp;
    lastDelta = delta;
    if (next === undefined || !fresh || event.timeStamp < busyUntil) return;

    busyUntil = event.timeStamp + DURATION;
    goal = next;
    if (REDUCED_MOTION.matches) {
      window.scrollTo(0, next);
    } else {
      cancelAnimationFrame(frame);
      glide(window.scrollY, next);
    }
  };

  window.addEventListener("wheel", turn, { passive: false, signal });
  signal.addEventListener("abort", settle);
}
