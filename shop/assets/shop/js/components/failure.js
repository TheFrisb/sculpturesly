import { onRequestFailure } from "../core/events.js";

const SOURCES = "a, button, form, input:not(dialog *), [data-saved-lists]";

export function failure(notice, { signal }) {
  const show = (event) => {
    if (event.detail.ctx?.sourceElement.matches(SOURCES)) notice.hidden = false;
  };

  const hide = () => {
    notice.hidden = true;
  };

  onRequestFailure(window, show, { signal });
  document.addEventListener("click", hide, { signal });
  document.addEventListener("input", hide, { signal });
}
