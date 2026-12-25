"""How wide words are in the typeface of the Journal's titles."""

WIDTHS = {
    " ": 0.16,
    "'": 0.18,
    ":;’": 0.24,
    ".,": 0.26,
    "l": 0.27,
    "!": 0.28,
    "j": 0.29,
    "i()": 0.3,
    't"/': 0.33,
    "J-": 0.34,
    "f": 0.35,
    "I1": 0.37,
    "?": 0.38,
    "s": 0.41,
    "5": 0.42,
    "cr7“”": 0.43,
    "3": 0.44,
    "z": 0.46,
    "ey69": 0.47,
    "v48": 0.48,
    "a02": 0.49,
    "–": 0.5,
    "x": 0.51,
    "bgq": 0.52,
    "ko": 0.53,
    "dpFL": 0.54,
    "huS": 0.55,
    "n€": 0.57,
    "T": 0.58,
    "PZ": 0.59,
    "E": 0.6,
    "C": 0.61,
    "Y": 0.62,
    "V": 0.63,
    "BU": 0.64,
    "AG": 0.65,
    "R": 0.66,
    "KOQ": 0.67,
    "DX": 0.69,
    "N&%": 0.73,
    "H": 0.74,
    "w": 0.76,
    "mM": 0.84,
    "W": 0.98,
}
LETTERS = {letter: width for letters, width in WIDTHS.items() for letter in letters}
OTHER_LETTER = 0.6
TIGHTENED = 0.012
TITLE_TIGHTENED = 0.03


def measure(*, text: str, tightened: float = TIGHTENED) -> float:
    """Return the width of a line of title, in em.

    Args:
        tightened: How much closer the letters stand than the typeface has them.
    """
    letters = sum(LETTERS.get(letter, OTHER_LETTER) for letter in text)
    return letters - tightened * len(text)


def measure_longest_word(*, text: str) -> float:
    """Return the width of the widest word of a title, in em.

    A word may break after a hyphen, so its parts count as words.
    """
    words = text.replace("-", "- ").split()
    return max((measure(text=word) for word in words), default=1.0)


def split_title(*, title: str) -> tuple[str, str]:
    """Split a title into two lines that are as even as its words allow."""
    words = title.split()
    breaks = [
        (" ".join(words[:place]), " ".join(words[place:]))
        for place in range(1, len(words))
    ]
    if not breaks:
        return title, ""
    return min(breaks, key=lambda lines: max(measure(text=line) for line in lines))
