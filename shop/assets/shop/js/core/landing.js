import { readCookie } from "./storage.js";

export function noteLanding(url) {
  const tagged = [...new URLSearchParams(location.search).keys()].some((key) =>
    key.startsWith("utm_"),
  );
  if (!url || (!tagged && !document.referrer)) return;
  const token = readCookie("csrftoken");
  if (!token) return;
  fetch(url, {
    method: "POST",
    headers: { "X-CSRFToken": token },
    body: new URLSearchParams({
      url: location.href,
      referrer: document.referrer,
    }),
    keepalive: true,
  }).catch(() => {});
}
