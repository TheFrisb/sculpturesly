const writer = (options) => {
  const format = new Intl.DateTimeFormat("en-GB", options);

  return (time) => format.format(new Date(time));
};
const pad = (number) => String(number).padStart(2, "0");

export const clock = writer({ hour: "2-digit", minute: "2-digit" });

export const day = writer({ day: "numeric", month: "long", year: "numeric" });

export const shortDay = writer({ day: "numeric", month: "long" });

const weekday = writer({ weekday: "long" });

export const longDay = (time, { hasYear = true } = {}) =>
  `${weekday(time)} ${hasYear ? day(time) : shortDay(time)}`;

export const isToday = (time) =>
  new Date(time).toDateString() === new Date().toDateString();

export const moment = (time) => `${longDay(time)}, ${clock(time)}`;

export const stamp = (time) =>
  isToday(time) ? clock(time) : `${shortDay(time)}, ${clock(time)}`;

export const atStamp = (time) =>
  isToday(time) ? `at ${clock(time)}` : `on ${stamp(time)}`;

export const isoDay = (time = Date.now()) => {
  const date = new Date(time);

  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
};

export const isoClock = (time) => {
  const date = new Date(time);

  return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
};

export const fromIsoDay = (text) => new Date(`${text}T12:00:00`);

/** Reads a day and a time as typed, or returns null. */
export function readMoment(dayText, clockText) {
  const [year, month, date] = dayText.split("-").map(Number);
  const [hours, minutes] = clockText.split(":").map(Number);

  if (!year || !month || !date || Number.isNaN(hours) || Number.isNaN(minutes))
    return null;
  const wanted = new Date(year, month - 1, date, hours, minutes);
  const isMissing =
    wanted.getHours() !== hours || wanted.getMinutes() !== minutes;

  return {
    time: isMissing ? new Date(year, month - 1, date, hours + 1, 0) : wanted,
    isMoved: isMissing,
  };
}

/** Names the place whose clock the times follow. */
export function placeName() {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone ?? "UTC";

  return zone.split("/").at(-1).replaceAll("_", " ");
}
