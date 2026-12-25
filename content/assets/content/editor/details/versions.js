import { fill, h } from "../dom.js";
import { day, moment } from "../dates.js";
import { ask } from "../dialog.js";
import { toolButton } from "../views/part.js";
import { group } from "./group.js";

/** Lists the versions, each to look at or to put back. */
export function createVersions(desk) {
  const list = h("ol", { class: "w-versions", role: "list" });
  const element = group("Versions", "versions", list);
  let drawn = "";

  async function putBack(version) {
    const when = day(version.published_at ?? version.created_at);
    const answer = await ask({
      title: `Put back the version of ${when}?`,
      text: "Today's text stays under Versions. Readers see nothing new until you publish.",
      buttons: [
        { label: "Keep today's text", value: false },
        { label: "Put it back", value: true, isMain: true },
      ],
    });
    if (answer) await desk.restore(version.id);
  }

  return {
    element,
    draw() {
      const { versions } = desk.state;
      const key = JSON.stringify(versions);
      element.hidden = !versions.length;
      if (key === drawn) return;
      drawn = key;
      fill(
        list,
        versions.map((version, index) => {
          const next = versions[index - 1];
          const words = version.is_public_now
            ? "Public now"
            : version.published_at
              ? next?.published_at
                ? `Public until ${day(next.published_at)}`
                : "It was public"
              : "Not public";
          return h(
            "li",
            {},
            h("strong", {}, moment(version.created_at)),
            h(
              "small",
              {},
              [words, version.update_note].filter(Boolean).join(". "),
            ),
            h(
              "span",
              { class: "w-moves" },
              toolButton("Look at it", () =>
                desk.openPreview({ version: version.id }),
              ),
              toolButton("Put it back", () => putBack(version)),
            ),
          );
        }),
      );
    },
  };
}
