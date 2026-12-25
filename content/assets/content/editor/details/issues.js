import { fill, h } from "../dom.js";
import { day } from "../dates.js";
import { toolButton } from "../views/part.js";
import { group } from "./group.js";

/** Shows what the shop found in a public story since it was written. */
export function createIssues(desk) {
  const list = h("ul", { class: "w-issues", role: "list" });
  const right = toolButton("The story is still right", async () => {
    if (!(await desk.confirm())) return;
    desk.say("The story is still right");
  });
  const element = group("Needs a look", "issues", list, right);

  return {
    element,
    draw() {
      const { issues } = desk.state;
      const key = JSON.stringify(issues);

      element.hidden = !issues.length;
      if (list.dataset.drawn === key) return;
      list.dataset.drawn = key;
      fill(
        list,
        issues.map((issue) =>
          h(
            "li",
            {},
            h("span", {}, `${issue.text}, since ${day(issue.created_at)}`),
            issue.block === null
              ? null
              : toolButton("Show it", () =>
                  desk.show({
                    code: issue.kind,
                    field: "body",
                    block: issue.block,
                  }),
                ),
          ),
        ),
      );
    },
  };
}
