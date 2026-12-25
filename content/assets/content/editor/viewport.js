const AIR = 48;
const BELOW = 120;
const KEYBOARD = 120;
const ZOOMED = 1.05;

const heightOver = (element) =>
  getComputedStyle(element).position === "sticky" ? element.offsetHeight : 0;

export const MARGIN = { top: AIR, right: 0, bottom: BELOW, left: 0 };

/** Keeps the cursor clear of what stands over the text and of the keyboard of a phone. */
export function followViewport({ bar, notices, toolbar, onkeyboard }) {
  const { classList, style } = document.documentElement;
  const view = window.visualViewport;
  const over = [bar, notices, toolbar];
  const heights = new ResizeObserver(measure);
  let free = view?.height ?? 0;

  function measure() {
    style.setProperty("--w-bar-now", `${bar.offsetHeight}px`);
    style.setProperty("--w-notices", `${heightOver(notices)}px`);
    MARGIN.top = AIR + over.reduce((sum, one) => sum + heightOver(one), 0);
  }

  function follow() {
    const covered = innerHeight - view.height - Math.max(0, view.offsetTop);
    const isZoomed = view.scale > ZOOMED;
    const hidden = isZoomed ? 0 : Math.max(0, covered);
    const isOpened = !isZoomed && view.height < free - KEYBOARD;

    style.setProperty("--keyboard", `${hidden}px`);
    classList.toggle("has-keyboard", hidden > KEYBOARD);
    measure();
    MARGIN.bottom = BELOW + hidden;
    free = view.height;
    if (isOpened) requestAnimationFrame(onkeyboard);
  }

  for (const element of over) heights.observe(element);
  if (!view) return;
  view.addEventListener("resize", follow);
  view.addEventListener("scroll", follow);
  follow();
}
