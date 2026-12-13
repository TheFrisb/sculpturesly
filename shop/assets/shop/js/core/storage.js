export function readStorage(name, key, fallback) {
  try {
    return JSON.parse(window[name].getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}

export function writeStorage(name, key, value) {
  try {
    window[name].setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}
