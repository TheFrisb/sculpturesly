const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)");
const HOVER = window.matchMedia("(hover: hover)");
const SWIPE = 40;
const ON_SCREEN = 0.25;
const KEY_STEPS = { ArrowLeft: -1, ArrowRight: 1 };

export function hero(element, { signal }) {
  const templates = [...element.querySelectorAll("[data-hero-template]")];
  if (!templates.length) return;

  const stack = element.querySelector("[data-hero-slides]");
  const controls = element.querySelector("[data-hero-controls]");
  const dots = [...element.querySelectorAll("[data-hero-dot]")];
  const pause = element.querySelector("[data-hero-pause]");
  const delay = Number(element.dataset.heroDelay);
  let slides = [];
  let current = 0;
  let wanted = 0;
  let timer = 0;
  let paused = false;
  let hovered = false;
  let focused = false;
  let onScreen = false;
  let drag = null;

  const play = (restart = false) => {
    const playing =
      !paused &&
      !hovered &&
      !focused &&
      onScreen &&
      !document.hidden &&
      !REDUCED_MOTION.matches;

    if (!restart && playing === element.hasAttribute("data-playing")) return;
    clearTimeout(timer);
    element.removeAttribute("data-playing");
    stack.setAttribute("aria-live", playing ? "off" : "polite");
    if (!playing) return;
    if (restart) void element.offsetWidth;
    element.setAttribute("data-playing", "");
    timer = setTimeout(() => show(current + 1), delay);
  };

  const show = async (index) => {
    const target = (index + slides.length) % slides.length;

    wanted = target;
    clearTimeout(timer);
    if (target !== current) {
      await slides[target]
        .querySelector("img")
        .decode()
        .catch(() => {});
    }
    if (signal.aborted || wanted !== target) return;
    current = target;
    slides.forEach((slide, position) => {
      slide.toggleAttribute("data-active", position === current);
      slide.inert = position !== current;
    });
    dots.forEach((dot, position) => {
      if (position === current) dot.setAttribute("aria-current", "true");
      else dot.removeAttribute("aria-current");
    });
    play(true);
  };

  const start = () => {
    if (signal.aborted) return;
    for (const template of templates) {
      const slide = template.content.firstElementChild.cloneNode(true);

      slide.inert = true;
      template.replaceWith(slide);
    }
    slides = [...stack.querySelectorAll("[data-hero-slide]")];
    hovered = HOVER.matches && element.matches(":hover");
    focused = Boolean(element.querySelector(":focus-visible"));
    element.style.setProperty("--hero-delay", `${delay}ms`);
    pause.hidden = REDUCED_MOTION.matches;
    controls.hidden = false;

    dots.forEach((dot, position) => {
      dot.addEventListener("click", () => show(position), { signal });
    });
    for (const button of controls.querySelectorAll("[data-hero-step]")) {
      button.addEventListener(
        "click",
        () => show(wanted + Number(button.dataset.heroStep)),
        { signal },
      );
    }
    pause.addEventListener(
      "click",
      () => {
        paused = !paused;
        hovered = false;
        focused = false;
        pause.toggleAttribute("data-paused", paused);
        pause.setAttribute(
          "aria-label",
          paused ? pause.dataset.labelPlay : pause.dataset.labelPause,
        );
        play();
      },
      { signal },
    );
    controls.addEventListener(
      "keydown",
      (event) => {
        const step = KEY_STEPS[event.key];

        if (!step || event.altKey || event.ctrlKey || event.metaKey) return;
        event.preventDefault();
        show(wanted + step);
      },
      { signal },
    );

    element.addEventListener(
      "pointerenter",
      (event) => {
        if (event.pointerType !== "mouse") return;
        hovered = true;
        play();
      },
      { signal },
    );
    element.addEventListener(
      "pointerleave",
      (event) => {
        if (event.pointerType !== "mouse") return;
        hovered = false;
        play();
      },
      { signal },
    );
    element.addEventListener(
      "focusin",
      (event) => {
        focused = event.target.matches(":focus-visible");
        play();
      },
      { signal },
    );
    element.addEventListener(
      "focusout",
      (event) => {
        if (element.contains(event.relatedTarget)) return;
        focused = false;
        play();
      },
      { signal },
    );
    element.addEventListener(
      "pointerdown",
      (event) => {
        drag =
          event.pointerType === "mouse" || !event.isPrimary
            ? null
            : { id: event.pointerId, x: event.clientX, y: event.clientY };
      },
      { signal },
    );
    element.addEventListener(
      "pointerup",
      (event) => {
        if (drag?.id !== event.pointerId) return;
        const x = event.clientX - drag.x;
        const y = event.clientY - drag.y;

        drag = null;
        if (Math.abs(x) < SWIPE || Math.abs(x) <= Math.abs(y)) return;
        show(wanted + (x < 0 ? 1 : -1));
      },
      { signal },
    );
    element.addEventListener(
      "pointercancel",
      () => {
        drag = null;
      },
      { signal },
    );
    document.addEventListener("visibilitychange", () => play(), { signal });
    REDUCED_MOTION.addEventListener(
      "change",
      () => {
        pause.hidden = REDUCED_MOTION.matches;
        play();
      },
      { signal },
    );
    observer.observe(element);
  };

  const observer = new IntersectionObserver(
    (entries) => {
      onScreen = entries.at(-1).isIntersecting;
      play();
    },
    { threshold: ON_SCREEN },
  );

  const whenIdle = () => {
    if (window.requestIdleCallback) {
      requestIdleCallback(start, { timeout: 2000 });
    } else {
      setTimeout(start, 200);
    }
  };

  signal.addEventListener("abort", () => {
    clearTimeout(timer);
    observer.disconnect();
  });
  if (document.readyState === "complete") {
    whenIdle();
  } else {
    window.addEventListener("load", whenIdle, { once: true, signal });
  }
}
