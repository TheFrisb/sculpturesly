const UNPARSED = "#010203";

let context;

function paint(value) {
  context.fillStyle = UNPARSED;
  context.fillStyle = value;
  if (context.fillStyle === UNPARSED) return false;
  context.fillRect(0, 0, 1, 1);
  return true;
}

export function tokenColors(element, names, { over }) {
  const styles = getComputedStyle(element);
  const read = (name) => styles.getPropertyValue(name).trim();
  const colors = {};

  context ??= Object.assign(document.createElement("canvas"), {
    width: 1,
    height: 1,
  }).getContext("2d", { willReadFrequently: true });
  for (const name of names) {
    context.clearRect(0, 0, 1, 1);
    if (!paint(read(over)) || !paint(read(name))) continue;
    const [red, green, blue] = context.getImageData(0, 0, 1, 1).data;

    colors[name] =
      "#" +
      [red, green, blue]
        .map((channel) => channel.toString(16).padStart(2, "0"))
        .join("");
  }
  return colors;
}

export function tokenValue(element, name) {
  return getComputedStyle(element).getPropertyValue(name).trim();
}
