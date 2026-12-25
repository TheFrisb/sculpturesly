import { h, setOff } from "../dom.js";
import { MOST_PHOTOS } from "../story.js";
import { createHead, createPart, toolButton } from "./part.js";

const SMALL_PHOTO = 640;

export const inRow = (count) => (count === 4 ? 2 : Math.min(3, count));

function measurePhoto(desk, { photo, upload }) {
  const card = desk.cards.get(`photo:${photo}`) ?? desk.photos.get(upload);

  return {
    width: card?.width || 0,
    height: card?.height || 0,
    aspect: card?.width && card?.height ? card.width / card.height : 4 / 3,
    card,
  };
}

function isBeside(desk, node) {
  if (node.attrs.layout === "beside") return true;
  if (node.childCount > 1) return false;
  const { width } = measurePhoto(desk, node.firstChild.attrs);

  return width > 0 && width < SMALL_PHOTO;
}

/** Shows up to six photos beside each other. */
export function pictures(desk) {
  return (props) => {
    const contentDOM = h("div", { class: "j-picture-row w-rows" });
    const add = toolButton("Add or change", () =>
      desk.choosePhotos({ into: props.getPos() }),
    );
    const head = createHead(desk, props, [add]);
    const dom = h("div", { class: "j-pictures" }, head.dom, contentDOM);

    function lay(node) {
      const count = node.childCount;
      const beside = isBeside(desk, node);
      const wide = beside ? 1 : inRow(count);
      const named = new Set([
        desk.get("opening") === "piece" ? desk.get("piece") : null,
      ]);
      const sizes = [];

      node.forEach((photo) => sizes.push(measurePhoto(desk, photo.attrs)));
      sizes.forEach(({ aspect, card }, index) => {
        const element = contentDOM.children[index];
        if (!element) return;
        const first = index - (index % wide);
        const row = sizes.slice(first, first + wide);
        const whole = row.reduce((sum, size) => sum + size.aspect, 0);
        const isNamed = card?.origin === "supplier" && named.has(card.product);

        element.style.setProperty("--a", aspect.toFixed(4));
        element.style.setProperty("--share", (aspect / whole).toFixed(5));
        element.style.setProperty("--gaps", row.length - 1);
        element.classList.toggle("is-alone", row.length === 1);
        element.toggleAttribute("data-named", isNamed);
        named.add(card?.product);
      });
    }

    return createPart(desk, props, {
      dom,
      contentDOM,
      head,
      draw(node) {
        dom.dataset.layout = isBeside(desk, node) ? "beside" : "wide";
        setOff(
          add,
          node.childCount >= MOST_PHOTOS && "Six photos are the most",
        );
        queueMicrotask(() => lay(node));
      },
    });
  };
}
