import { ask } from "./dialog.js";
import { count } from "./dom.js";

/** Asks before the page is left with something that only this browser holds. */
export function guardLeaving(desk, back) {
  function stop(event) {
    const isSafe = desk.keep.isAble || !desk.isDirty();

    if (isSafe && !desk.photos.countOpen()) return;
    event.preventDefault();
    event.returnValue = "";
  }

  async function askFirst(event) {
    const waiting = desk.photos.countWaiting();
    if (!waiting || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    const answer = await ask({
      title: count(
        waiting,
        "1 photo is not sent yet",
        "{n} photos are not sent yet",
      ),
      text: "It is lost when you leave this page. Wait until it is sent, or leave without it.",
      buttons: [
        { label: "Leave", value: true },
        { label: "Stay", value: false, isMain: true },
      ],
    });
    if (!answer) return;
    removeEventListener("beforeunload", stop);
    location.href = back.href;
  }

  addEventListener("beforeunload", stop);
  back.addEventListener("click", askFirst);
}
