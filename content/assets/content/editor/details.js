import { h, write } from "./dom.js";
import { createBefore } from "./details/before.js";
import { createFoot } from "./details/foot.js";
import { group } from "./details/group.js";
import { createIssues } from "./details/issues.js";
import { createSearch } from "./details/search.js";
import { createVersions } from "./details/versions.js";
import { createWhere } from "./details/where.js";
import { createFacts, describeFacts } from "./facts.js";
import { createSources } from "./sources.js";

/** Builds everything beside the text, from "Before you publish" to the versions. */
export function createDetails(desk) {
  const groups = {
    before: createBefore(desk),
    issues: createIssues(desk),
    where: createWhere(desk),
    search: createSearch(desk),
    facts: createFactGroup(desk),
    sources: createSourceGroup(desk),
    versions: createVersions(desk),
    foot: createFoot(desk),
  };
  const element = h(
    "aside",
    { class: "w-details", "aria-label": "Details", "data-area": "" },
    Object.values(groups).map((group) => group.element),
  );

  return {
    element,
    draw() {
      for (const group of Object.values(groups)) group.draw();
    },
    groups,
  };
}

function createFactGroup(desk) {
  const facts = createFacts(desk);
  const words = h("p", { class: "w-hint" });
  const element = group("Facts in this story", "facts", words, facts.element);

  return {
    element,
    list: facts,
    draw() {
      const { total, checked } = describeFacts(desk);
      write(words, total ? `${checked} of ${total} checked` : "");
      words.hidden = !total;
      facts.draw();
    },
  };
}

function createSourceGroup(desk) {
  const sources = createSources(desk);
  const element = group(
    "Sources",
    "sources",
    h("p", { class: "w-help" }, "They stand at the end of the story."),
    sources.element,
  );

  return { element, draw: sources.draw };
}
