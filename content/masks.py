"""Masks: which pixels of a picture belong to something.

A mask is an image of mode L that holds 0 and 255. Pillow alone does the work. A step
that Pillow is slow at is done on the whole mask as one long number, a bit for a pixel,
and needs a width that is a multiple of 8 (see pad).
"""

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import reduce

from PIL import Image, ImageChops

type Mask = Image.Image
type Box = tuple[int, int, int, int]
type Run = tuple[int, int, int]

RUN = re.compile(rb"\xff+")
TO_BITS = [0] * 128 + [255] * 128


@dataclass(frozen=True, slots=True)
class Part:
    """A connected part of a mask, as runs of pixels: a row, a start and an end each."""

    area: int
    runs: list[Run]
    box: Box


def make_table(function: Callable[[int], float]) -> list[int]:
    """Return what a function makes of each tone, for Image.point."""
    return [min(255, max(0, round(function(tone)))) for tone in range(256)]


def up_to(image: Image.Image, tone: int) -> Mask:
    """Return where an image has at most this tone."""
    return image.point([255] * (tone + 1) + [0] * (255 - tone))


def above(image: Image.Image, tone: int) -> Mask:
    """Return where an image has more than this tone."""
    return image.point([0] * (tone + 1) + [255] * (255 - tone))


def join(*masks: Mask) -> Mask:
    """Return what is in any of the masks."""
    return reduce(ImageChops.lighter, masks)


def overlap(*masks: Mask) -> Mask:
    """Return what is in all of the masks."""
    return reduce(ImageChops.darker, masks)


def take_away(mask: Mask, other: Mask) -> Mask:
    """Return what is in a mask and not in the other."""
    return ImageChops.subtract(mask, other)


def count(mask: Mask) -> int:
    """Return how many pixels a mask holds."""
    return mask.histogram()[255]


def round_up(length: int) -> int:
    """Return the next multiple of 8."""
    return -(-length // 8) * 8


def pad(image: Image.Image) -> Image.Image:
    """Return an image on black whose width is a multiple of 8."""
    page = Image.new(image.mode, (round_up(image.width), image.height))
    page.paste(image)
    return page


def grow(mask: Mask, steps: int, within: Mask | None = None) -> Mask:
    """Return a mask that is wider by some pixels, and never leaves another one."""
    limit = None if within is None else _to_bits(within)
    return _from_bits(_swell(_to_bits(mask), mask.width, steps, limit), mask.size)


def shrink(mask: Mask, steps: int) -> Mask:
    """Return a mask that is narrower by some pixels."""
    return ImageChops.invert(grow(ImageChops.invert(mask), steps))


def share_out(room: Mask, first: Mask, second: Mask, steps: int) -> Mask:
    """Let two masks grow into the same room, and return what the first one takes."""
    free, mine, theirs = _to_bits(room), _to_bits(first), _to_bits(second)
    for _ in range(steps):
        mine = _swell(mine, room.width, 1, free) & ~theirs
        theirs = _swell(theirs, room.width, 1, free) & ~mine
    return _from_bits(mine, room.size)


def find_highest(image: Image.Image, radius: int) -> Image.Image:
    """Return the highest tone within radius pixels of each, in a square."""
    window = 2 * radius + 1
    for right, down in ((1, 0), (0, 1)):
        done, best = 1, image
        while done < window:
            step = min(done, window - done)
            moved = ImageChops.offset(best, step * right, step * down)
            best = ImageChops.lighter(best, moved)
            done += step
        image = ImageChops.offset(best, -radius * right, -radius * down)
    return image


def find_parts(mask: Mask) -> list[Part]:
    """Return the connected parts of a mask, put together from its runs row by row."""
    parents: list[int] = []
    runs: list[Run] = []

    def find_root(number: int) -> int:
        while parents[number] != number:
            parents[number] = parents[parents[number]]
            number = parents[number]
        return number

    above_it: list[int] = []
    row: list[int] = []
    y = -1
    for run in _list_runs(mask):
        if run[0] != y:
            above_it = row if run[0] == y + 1 else []
            row, y = [], run[0]
        number = len(runs)
        runs.append(run)
        parents.append(number)
        row.append(number)
        while above_it and runs[above_it[0]][2] <= run[1]:
            above_it.pop(0)
        for other in above_it:
            if runs[other][1] >= run[2]:
                break
            one, two = find_root(other), find_root(number)
            parents[max(one, two)] = min(one, two)
    groups: dict[int, list[Run]] = {}
    for number, run in enumerate(runs):
        groups.setdefault(find_root(number), []).append(run)
    return [_build_part(group) for group in groups.values()]


def draw_parts(
    parts: Iterable[Part], size: tuple[int, int], origin: tuple[int, int] = (0, 0)
) -> Mask:
    """Return the mask of some parts, on a picture that begins at origin."""
    width, height = size
    data = bytearray(width * height)
    white = b"\xff" * width
    for part in parts:
        for y, left, right in part.runs:
            base = (y - origin[1]) * width - origin[0]
            data[base + left : base + right] = white[: right - left]
    return Image.frombytes("L", size, bytes(data))


def crop_part(part: Part, margin: int) -> tuple[Box, Mask]:
    """Return a part on a small mask of its own, and the box where that lies."""
    left, top, right, bottom = part.box
    origin = (left - margin, top - margin)
    size = (round_up(right - left + 2 * margin), bottom - top + 2 * margin)
    box = (*origin, origin[0] + size[0], origin[1] + size[1])
    return box, draw_parts([part], size, origin)


def find_core(mask: Mask) -> Mask:
    """Return a mask without the pixels at its rim, or as it is when it is that thin."""
    core = shrink(mask, 1)
    return core if core.getbbox() else mask


def rank(histogram: Sequence[int], share: float) -> int:
    """Return the tone that a share of the counted pixels does not go above."""
    wanted = sum(histogram) * share
    seen = 0
    for tone, number in enumerate(histogram):
        seen += number
        if seen and seen >= wanted:
            return tone
    return 0


def _to_bits(mask: Mask) -> int:
    return int.from_bytes(mask.point(TO_BITS, "1").tobytes(), "big")


def _from_bits(bits: int, size: tuple[int, int]) -> Mask:
    width, height = size
    kept = bits & ((1 << width * height) - 1)
    data = kept.to_bytes(width * height // 8, "big")
    return Image.frombytes("1", size, data).convert("L")


def _swell(bits: int, width: int, steps: int, limit: int | None) -> int:
    """Widen a mask step by step, in turns as a cross and as a square."""
    for step in range(steps):
        if step % 2:
            bits |= bits >> 1 | bits << 1
            bits |= bits >> width | bits << width
        else:
            bits |= bits >> 1 | bits << 1 | bits >> width | bits << width
        if limit is not None:
            bits &= limit
    return bits


def _list_runs(mask: Mask) -> Iterable[Run]:
    """Yield the runs of a mask row by row, each cut where its row ends."""
    width = mask.width
    for found in RUN.finditer(mask.tobytes()):
        start, end = found.span()
        while start < end:
            y, left = divmod(start, width)
            right = min(width, left + end - start)
            yield y, left, right
            start += right - left


def _build_part(runs: list[Run]) -> Part:
    return Part(
        area=sum(right - left for _, left, right in runs),
        runs=runs,
        box=(
            min(run[1] for run in runs),
            runs[0][0],
            max(run[2] for run in runs),
            runs[-1][0] + 1,
        ),
    )
