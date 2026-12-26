const FADE_FROM = 4;

export function picks(list, { signal, onPick }) {
  const items = [...list.querySelectorAll("[data-pick]")];
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  let current = 0;

  const fade = () => {
    const across = list.scrollWidth - list.clientWidth;
    const down = list.scrollHeight - list.clientHeight;
    const isColumn = down > across;
    const position = isColumn ? list.scrollTop : list.scrollLeft;
    const room = isColumn ? down : across;

    list.toggleAttribute("data-before", position > FADE_FROM);
    list.toggleAttribute("data-after", position < room - FADE_FROM);
  };

  const reveal = (behavior) => {
    const item = items[current].getBoundingClientRect();
    const box = list.getBoundingClientRect();

    list.scrollBy({
      left: item.left - box.left - (box.width - item.width) / 2,
      top: item.top - box.top - (box.height - item.height) / 2,
      behavior: calm.matches ? "instant" : behavior,
    });
  };

  const mark = (index) => {
    const moved = index !== current;

    current = index;
    items.forEach((item, position) => {
      if (position === index) item.setAttribute("aria-current", "true");
      else item.removeAttribute("aria-current");
      item.tabIndex = position === index ? 0 : -1;
    });
    if (moved) reveal("smooth");
  };

  items.forEach((item, index) => {
    item.addEventListener(
      "click",
      (event) => {
        event.preventDefault();
        onPick(index);
      },
      { signal },
    );
    item.addEventListener(
      "keydown",
      (event) => {
        const next = {
          ArrowLeft: index - 1,
          ArrowUp: index - 1,
          ArrowRight: index + 1,
          ArrowDown: index + 1,
          Home: 0,
          End: items.length - 1,
        }[event.key];

        if (!items[next]) return;
        event.preventDefault();
        event.stopPropagation();
        onPick(next);
        items[next].focus({ preventScroll: true });
      },
      { signal },
    );
  });

  list.addEventListener("scroll", fade, { passive: true, signal });

  const watcher = new ResizeObserver(() => {
    reveal("instant");
    fade();
  });

  watcher.observe(list);
  signal.addEventListener("abort", () => watcher.disconnect(), { once: true });
  mark(0);
  return { mark };
}
