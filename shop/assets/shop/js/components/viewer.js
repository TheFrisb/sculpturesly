import { lockPage, unlockPage } from "../core/page-lock.js";

export function viewer(dialog, { signal }) {
  const openers = [...document.querySelectorAll("[data-viewer-open]")];
  const track = dialog.querySelector("[data-viewer-track]");
  const count = dialog.querySelector("[data-viewer-count]");
  const caption = dialog.querySelector("[data-viewer-caption]");
  const template = dialog.querySelector("[data-viewer-slide]");
  const steps = [...dialog.querySelectorAll("[data-viewer-step]")];
  let current = 0;
  let active = null;

  const slides = openers.map((opener) => {
    const slide = template.content.firstElementChild.cloneNode(true);
    const picture = opener.querySelector("picture").cloneNode(true);
    const image = picture.querySelector("img");

    for (const source of picture.querySelectorAll("source")) {
      source.sizes = template.dataset.sizes;
    }
    image.className = template.dataset.imageClass;
    image.loading = "lazy";
    image.removeAttribute("fetchpriority");
    slide.append(picture);
    track.append(slide);
    return slide;
  });

  const render = () => {
    count.textContent = `${current + 1} / ${slides.length}`;
    caption.textContent = slides[current].querySelector("img").alt;
    for (const step of steps) {
      const next = current + Number(step.dataset.viewerStep);
      step.disabled = next < 0 || next >= slides.length;
    }
  };

  const show = (index, behavior) => {
    current = Math.max(0, Math.min(index, slides.length - 1));
    track.scrollTo({ left: slides[current].offsetLeft, behavior });
    render();
  };

  openers.forEach((opener, index) => {
    opener.addEventListener(
      "click",
      () => {
        active = opener;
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
      () => show(current + Number(step.dataset.viewerStep), "smooth"),
      { signal },
    );
  }

  track.addEventListener(
    "scroll",
    () => {
      const index = Math.round(track.scrollLeft / track.clientWidth);
      if (index === current) return;
      current = index;
      render();
    },
    { passive: true, signal },
  );

  dialog.addEventListener(
    "keydown",
    (event) => {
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
      unlockPage(dialog);
      active?.focus();
    },
    { signal },
  );
}
