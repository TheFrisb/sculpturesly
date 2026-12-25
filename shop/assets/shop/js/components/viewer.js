import { lockPage, unlockPage } from "../core/page-lock.js";

const TAP_SCALE = 2.5;
const MAX_SCALE = 4;
const DOUBLE_TAP_MS = 300;
const TOUCH_CLICK_MS = 800;
const KEY_PAN = 0.1;

export function viewer(dialog, { signal }) {
  const openers = [...document.querySelectorAll("[data-viewer-open]")];
  const track = dialog.querySelector("[data-viewer-track]");
  const count = dialog.querySelector("[data-viewer-count]");
  const caption = dialog.querySelector("[data-viewer-caption]");
  const template = dialog.querySelector("[data-viewer-slide]");
  const steps = [...dialog.querySelectorAll("[data-viewer-step]")];
  const zoomButton = dialog.querySelector("[data-viewer-zoom]");
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  let current = 0;
  let zoom = { scale: 1, x: 0, y: 0 };
  let gesture = null;
  let lastTap = null;
  let lastTouch = 0;

  const slides = openers.map((opener) => {
    const slide = template.content.firstElementChild.cloneNode(true);
    const crop = opener.querySelector("[data-viewer-crop]");

    if (crop) {
      const layer = document.createElement("div");

      layer.className = template.dataset.cropClass;
      layer.dataset.viewerLayer = "";
      layer.append(crop.cloneNode(true));
      layer.querySelector("img").draggable = false;
      slide.toggleAttribute("data-cutout", true);
      slide.append(layer);
      track.append(slide);
      return slide;
    }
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
    if (!layerOf(slide).matches("img")) return;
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
    zoomButton.setAttribute("aria-pressed", String(zoomed));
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

  const point = (slide, clientX, clientY) => {
    const box = slide.getBoundingClientRect();
    return [clientX - box.left, clientY - box.top];
  };

  const render = () => {
    count.hidden = slides.length < 2;
    count.textContent = `${current + 1} / ${slides.length}`;
    const mark = openers[current].querySelector("[data-viewer-mark]");
    const { alt } = slides[current].querySelector("img");
    caption.textContent = mark ? `${mark.textContent}. ${alt}` : alt;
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

  openers.forEach((opener, index) => {
    opener.addEventListener(
      "click",
      () => {
        lockPage(dialog, { signal });
        dialog.showModal();
        show(index, "instant");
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

  zoomButton.addEventListener(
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
      toggleAt(...point(slide, event.clientX, event.clientY));
    },
    { signal },
  );

  track.addEventListener(
    "mousemove",
    (event) => {
      if (zoom.scale === 1 || Date.now() - lastTouch < TOUCH_CLICK_MS) return;
      const slide = slides[current];
      const [x, y] = point(slide, event.clientX, event.clientY);
      zoom.x = -(x / slide.clientWidth) * slide.clientWidth * (zoom.scale - 1);
      zoom.y =
        -(y / slide.clientHeight) * slide.clientHeight * (zoom.scale - 1);
      apply();
    },
    { signal },
  );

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
