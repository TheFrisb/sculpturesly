import { lockPage, unlockPage } from "../core/page-lock.js";
import { picks } from "../core/picks.js";

const TAP_SCALE = 2.5;
const MAX_SCALE = 4;
const DOUBLE_TAP_MS = 300;
const TOUCH_CLICK_MS = 800;
const KEY_PAN = 0.1;
const SCALE_STEP = 1.6;
const WHEEL_PIXELS = 400;
const DRAG_FROM = 4;
const SETTLE_MS = 400;

export function viewer(dialog, { signal }) {
  const openers = [...document.querySelectorAll("[data-viewer-open]")];
  const track = dialog.querySelector("[data-viewer-track]");
  const count = dialog.querySelector("[data-viewer-count]");
  const status = dialog.querySelector("[data-viewer-status]");
  const caption = dialog.querySelector("[data-viewer-caption]");
  const template = dialog.querySelector("[data-viewer-slide]");
  const steps = [...dialog.querySelectorAll("[data-viewer-step]")];
  const zoomButton = dialog.querySelector("[data-viewer-zoom]");
  const scales = [...dialog.querySelectorAll("[data-viewer-scale]")];
  const list = dialog.querySelector("[data-picks]");
  const isDragged = scales.length > 0;
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  let current = 0;
  let zoom = { scale: 1, x: 0, y: 0 };
  let gesture = null;
  let lastTap = null;
  let lastTouch = 0;
  let drag = null;
  let hasDragged = false;
  let settling = null;

  const slides = openers.map((opener) => {
    const slide = template.content.firstElementChild.cloneNode(true);
    const picture = opener.querySelector("picture").cloneNode(true);
    const image = picture.querySelector("img");

    picture.removeAttribute("class");
    for (const element of [...picture.querySelectorAll("source"), image]) {
      element.sizes = "100vw";
    }
    image.loading = "lazy";
    image.removeAttribute("fetchpriority");
    image.draggable = false;
    image.className = template.dataset.imageClass;
    image.dataset.viewerLayer = "";
    slide.toggleAttribute("data-cutout", "viewerCutout" in opener.dataset);
    slide.append(picture);
    track.append(slide);
    return slide;
  });

  const layerOf = (slide) => slide.querySelector("[data-viewer-layer]");

  const sharpen = () => {
    const slide = slides[current];
    const width = Math.ceil(slide.clientWidth * zoom.scale);
    for (const element of slide.querySelectorAll("source, img")) {
      element.sizes = `${width}px`;
    }
  };

  const apply = () => {
    const zoomed = zoom.scale > 1;
    layerOf(slides[current]).style.transform = zoomed
      ? `translate(${zoom.x}px, ${zoom.y}px) scale(${zoom.scale})`
      : "";
    dialog.toggleAttribute("data-zoomed", zoomed);
    zoomButton?.setAttribute("aria-pressed", String(zoomed));
    for (const button of scales) {
      const isAtEnd =
        Number(button.dataset.viewerScale) < 0
          ? !zoomed
          : zoom.scale >= MAX_SCALE;
      button.setAttribute("aria-disabled", String(isAtEnd));
    }
  };

  const clamp = () => {
    const { clientWidth: width, clientHeight: height } = slides[current];
    zoom.x = Math.min(0, Math.max(width - width * zoom.scale, zoom.x));
    zoom.y = Math.min(0, Math.max(height - height * zoom.scale, zoom.y));
  };

  const zoomAt = (scale, x, y) => {
    const next = Math.min(MAX_SCALE, Math.max(1, scale));
    zoom = {
      scale: next,
      x: x - ((x - zoom.x) * next) / zoom.scale,
      y: y - ((y - zoom.y) * next) / zoom.scale,
    };
    clamp();
    apply();
    if (next > 1) sharpen();
  };

  const reset = () => {
    if (zoom.scale === 1) return;
    zoom = { scale: 1, x: 0, y: 0 };
    apply();
  };

  const toggleAt = (x, y) =>
    zoom.scale > 1 ? zoomAt(1, x, y) : zoomAt(TAP_SCALE, x, y);

  const zoomBy = (factor) => {
    const { clientWidth, clientHeight } = slides[current];
    const scale = zoom.scale * factor;

    zoomAt(scale < 1.1 ? 1 : scale, clientWidth / 2, clientHeight / 2);
  };

  const point = (slide, clientX, clientY) => {
    const box = slide.getBoundingClientRect();
    return [clientX - box.left, clientY - box.top];
  };

  const render = () => {
    count.hidden = slides.length < 2;
    count.textContent = `${current + 1} / ${slides.length}`;
    const mark = openers[current].querySelector("[data-viewer-mark]");
    const { alt } = slides[current].querySelector("img");
    const words = mark ? `${mark.textContent}. ${alt}` : alt;
    if (caption) caption.textContent = words;
    slides.forEach((slide, index) =>
      slide.setAttribute("aria-hidden", String(index !== current)),
    );
    clearTimeout(settling);
    settling = setTimeout(() => {
      status.textContent = `Photograph ${current + 1} of ${slides.length}: ${words}`;
    }, SETTLE_MS);
    thumbnails?.mark(current);
    for (const step of steps) {
      const next = current + Number(step.dataset.viewerStep);
      step.hidden = slides.length < 2;
      step.setAttribute(
        "aria-disabled",
        String(next < 0 || next >= slides.length),
      );
    }
  };

  const show = (index, behavior) => {
    reset();
    current = Math.max(0, Math.min(index, slides.length - 1));
    track.scrollTo({
      left: slides[current].offsetLeft,
      behavior: calm.matches ? "instant" : behavior,
    });
    render();
  };

  signal.addEventListener("abort", () => clearTimeout(settling));

  const thumbnails = list
    ? picks(list, {
        signal,
        onPick: (index) =>
          show(index, Math.abs(index - current) > 1 ? "instant" : "smooth"),
      })
    : null;

  openers.forEach((opener, index) => {
    opener.addEventListener(
      "click",
      () => {
        lockPage(dialog, { signal });
        dialog.showModal();
        show(index, "instant");
        apply();
        track.focus();
      },
      { signal },
    );
  });

  for (const step of steps) {
    step.addEventListener(
      "click",
      () => {
        if (step.getAttribute("aria-disabled") === "true") return;
        show(current + Number(step.dataset.viewerStep), "smooth");
      },
      { signal },
    );
  }

  zoomButton?.addEventListener(
    "click",
    () => {
      const slide = slides[current];
      toggleAt(slide.clientWidth / 2, slide.clientHeight / 2);
    },
    { signal },
  );

  track.addEventListener(
    "scroll",
    () => {
      const index = Math.round(track.scrollLeft / track.clientWidth);
      if (index === current) return;
      reset();
      current = index;
      render();
    },
    { passive: true, signal },
  );

  track.addEventListener(
    "click",
    (event) => {
      const slide = event.target.closest("[data-viewer-track] > *");
      if (!slide || Date.now() - lastTouch < TOUCH_CLICK_MS) return;
      if (hasDragged) return;
      toggleAt(...point(slide, event.clientX, event.clientY));
    },
    { signal },
  );

  track.addEventListener(
    "mousemove",
    (event) => {
      if (isDragged || zoom.scale === 1) return;
      if (Date.now() - lastTouch < TOUCH_CLICK_MS) return;
      const slide = slides[current];
      const [x, y] = point(slide, event.clientX, event.clientY);
      zoom.x = -(x / slide.clientWidth) * slide.clientWidth * (zoom.scale - 1);
      zoom.y =
        -(y / slide.clientHeight) * slide.clientHeight * (zoom.scale - 1);
      apply();
    },
    { signal },
  );

  if (isDragged) {
    for (const button of scales) {
      button.addEventListener(
        "click",
        () => zoomBy(SCALE_STEP ** Number(button.dataset.viewerScale)),
        { signal },
      );
    }

    track.addEventListener(
      "wheel",
      (event) => {
        if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
        event.preventDefault();
        zoomAt(
          zoom.scale * Math.exp(-event.deltaY / WHEEL_PIXELS),
          ...point(slides[current], event.clientX, event.clientY),
        );
      },
      { passive: false, signal },
    );

    track.addEventListener(
      "mousedown",
      (event) => {
        hasDragged = false;
        if (event.button !== 0 || zoom.scale === 1) return;
        event.preventDefault();
        track.focus({ preventScroll: true });
        drag = { x: event.clientX, y: event.clientY, start: { ...zoom } };
      },
      { signal },
    );

    window.addEventListener(
      "mousemove",
      (event) => {
        if (!drag) return;
        const x = event.clientX - drag.x;
        const y = event.clientY - drag.y;

        if (!hasDragged && Math.hypot(x, y) < DRAG_FROM) return;
        hasDragged = true;
        dialog.toggleAttribute("data-moving", true);
        zoom = { ...drag.start, x: drag.start.x + x, y: drag.start.y + y };
        clamp();
        apply();
      },
      { signal },
    );

    window.addEventListener(
      "mouseup",
      () => {
        if (!drag) return;
        drag = null;
        dialog.removeAttribute("data-moving");
      },
      { signal },
    );
  }

  const touchPoints = (touches) =>
    [...touches].map((touch) =>
      point(slides[current], touch.clientX, touch.clientY),
    );

  const startGesture = (touches) => {
    const points = touchPoints(touches);
    if (points.length >= 2) {
      const [[ax, ay], [bx, by]] = points;
      gesture = {
        kind: "pinch",
        distance: Math.hypot(bx - ax, by - ay) || 1,
        middle: [(ax + bx) / 2, (ay + by) / 2],
        start: { ...zoom },
      };
    } else if (zoom.scale > 1 && points.length === 1) {
      gesture = { kind: "pan", origin: points[0], start: { ...zoom } };
    } else {
      gesture = null;
    }
    dialog.toggleAttribute("data-moving", gesture !== null);
  };

  track.addEventListener(
    "touchstart",
    (event) => {
      lastTouch = Date.now();
      startGesture(event.touches);
    },
    { passive: true, signal },
  );

  track.addEventListener(
    "touchmove",
    (event) => {
      if (!gesture) return;
      if (event.cancelable) event.preventDefault();
      const points = touchPoints(event.touches);
      const { start } = gesture;
      if (gesture.kind === "pinch" && points.length >= 2) {
        const [[ax, ay], [bx, by]] = points;
        const scale = Math.min(
          MAX_SCALE,
          Math.max(
            1,
            (start.scale * Math.hypot(bx - ax, by - ay)) / gesture.distance,
          ),
        );
        const [mx, my] = gesture.middle;
        const [nx, ny] = [(ax + bx) / 2, (ay + by) / 2];
        zoom = {
          scale,
          x: nx - ((mx - start.x) * scale) / start.scale,
          y: ny - ((my - start.y) * scale) / start.scale,
        };
      } else if (gesture.kind === "pan" && points.length === 1) {
        const [[x, y]] = points;
        zoom = {
          ...start,
          x: start.x + x - gesture.origin[0],
          y: start.y + y - gesture.origin[1],
        };
      }
      clamp();
      apply();
    },
    { passive: false, signal },
  );

  track.addEventListener(
    "touchend",
    (event) => {
      lastTouch = Date.now();
      const wasPinch = gesture?.kind === "pinch";
      if (wasPinch && zoom.scale > 1) sharpen();
      startGesture(event.touches);
      if (
        wasPinch ||
        event.touches.length ||
        event.changedTouches.length !== 1
      ) {
        lastTap = null;
        return;
      }
      const touch = event.changedTouches[0];
      const [x, y] = point(slides[current], touch.clientX, touch.clientY);
      const now = Date.now();
      if (
        lastTap &&
        now - lastTap.time < DOUBLE_TAP_MS &&
        Math.hypot(x - lastTap.x, y - lastTap.y) < 30
      ) {
        lastTap = null;
        toggleAt(x, y);
      } else {
        lastTap = { time: now, x, y };
      }
    },
    { passive: true, signal },
  );

  dialog.addEventListener("gesturestart", (event) => event.preventDefault(), {
    signal,
  });

  track.addEventListener(
    "touchcancel",
    () => {
      gesture = null;
      dialog.removeAttribute("data-moving");
    },
    { passive: true, signal },
  );

  dialog.addEventListener(
    "keydown",
    (event) => {
      if (isDragged && ["+", "=", "-"].includes(event.key)) {
        event.preventDefault();
        zoomBy(event.key === "-" ? 1 / SCALE_STEP : SCALE_STEP);
        return;
      }
      const moves = {
        ArrowLeft: [1, 0],
        ArrowRight: [-1, 0],
        ArrowUp: [0, 1],
        ArrowDown: [0, -1],
      };
      if (!(event.key in moves)) return;
      if (zoom.scale > 1) {
        event.preventDefault();
        const slide = slides[current];
        const [dx, dy] = moves[event.key];
        zoom.x += dx * slide.clientWidth * KEY_PAN * zoom.scale;
        zoom.y += dy * slide.clientHeight * KEY_PAN * zoom.scale;
        clamp();
        apply();
        return;
      }
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      show(current + (event.key === "ArrowRight" ? 1 : -1), "smooth");
    },
    { signal },
  );

  dialog
    .querySelector("[data-viewer-close]")
    .addEventListener("click", () => dialog.close(), { signal });

  dialog.addEventListener(
    "close",
    () => {
      drag = null;
      dialog.removeAttribute("data-moving");
      reset();
      unlockPage(dialog);
      openers[current].scrollIntoView({
        behavior: "instant",
        block: "nearest",
        inline: "start",
      });
      openers[current].focus({ preventScroll: true });
    },
    { signal },
  );
}
