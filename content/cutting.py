"""Cuts a piece out of its photo, with Pillow alone.

Most photos show a piece on pure white with a shadow that a program laid under it: the
outline of the piece, blurred, moved aside and printed in a light black. How strong, how
blurred and how far differs from photo to photo, so that is measured first. From then on
the tone of the ground is known everywhere, and a light spot inside the outline can be
judged: where the ground shows through it has that tone, and where it is glass, marble
or a reflection it has another.

A piece that does not come out clean is said to be rough. It is lifted off its photo so
that it can stand on white again, where it looks as it did.
"""

from dataclasses import dataclass
from itertools import product
from math import ceil, sqrt, sumprod
from operator import itemgetter
from typing import NamedTuple

from PIL import Image, ImageChops, ImageFilter, ImageMath, ImageOps
from PIL.ImageChops import invert

from content.masks import (
    Box,
    Mask,
    Part,
    above,
    count,
    crop_part,
    draw_parts,
    find_core,
    find_highest,
    find_parts,
    grow,
    join,
    make_table,
    overlap,
    pad,
    rank,
    round_up,
    share_out,
    shrink,
    take_away,
    up_to,
)

OVERVIEW = 500
MARGIN = 24
CREEP = 5
SEAM = 8
MOST_SPOTS = 400
MOST_STRAY = 0.025
MOST_DOUBT = 0.0015
MOST_SLITS = 0.0055
MOST_FAINT = 0.1
MOST_LIFTED = 0.05
EMPTY = 8
PALE_TONE = 50
MOST_BREAK = 10


@dataclass(frozen=True, slots=True)
class Way:
    """How boldly the ground is taken away.

    slack is how far the tone in a gap may be from the tone of the ground, and balls are
    the sizes of the ball that finds the ground: a large one stays out of narrow places.
    """

    slack: float = 1.0
    balls: tuple[int, ...] = (2, 10, 18)


USUAL = Way()
OPEN = Way(slack=2.5)
PALE = Way(slack=0.6, balls=(6, 12))


@dataclass(frozen=True, slots=True)
class CutOut:
    """A piece without the ground of its photo.

    One that is_rough looks right on white alone. A photo with a ground of its own, such
    as a room, stays a photo.
    """

    picture: Image.Image
    is_rough: bool


class Shadow(NamedTuple):
    """A shadow under a piece. The least of several fits the ground best.

    error is how far the tones of the ground are from it, on the whole.
    """

    error: float = 0.0
    strength: float = 0.0
    blur: float = 1.0
    right: float = 0.0
    down: float = 0.0

    def resize(self, factor: float) -> "Shadow":
        """Return the same shadow on a picture that is factor times as large."""
        moved = (value * factor for value in self[2:])
        return Shadow(self.error, self.strength, *moved)


@dataclass(frozen=True, slots=True)
class Sheet:
    """A copy of the photo with what is asked of it again and again.

    dark is how far a pixel is from white, tint how far from grey, and grain how far
    from its neighbours. line is the same for wider and softer edges, and hue is the
    tint without noise.
    """

    image: Image.Image
    low: Image.Image
    high: Image.Image
    dark: Image.Image
    tint: Image.Image
    hue: Image.Image
    grain: Image.Image
    line: Image.Image


@dataclass(slots=True, eq=False)
class Spot:
    """A calm, light part inside the outline: a gap with the ground in it, or not.

    A value with high is one that a tenth of the pixels goes above. open is the share of
    the rim that touches the ground, step how sharply the piece begins around it, and
    step_low the same for the softest quarter of the rim. darker and lighter say how far
    it is from the tone that the ground would have. It is_known where a shadow lies:
    elsewhere the ground is white like much else.
    """

    part: Part
    box: Box
    core: Mask
    open: float
    dark: int
    dark_high: int
    tint: int
    tint_high: int
    grain: float
    step: int
    step_low: int
    darker: int = 0
    darker_high: int = 0
    lighter: int = 0
    lighter_high: int = 0
    is_known: bool = False

    def fits(self, **most: float) -> bool:
        """Return whether none of the named values is above its limit."""
        return all(getattr(self, name) <= limit for name, limit in most.items())


@dataclass(frozen=True, slots=True)
class Draft:
    """A photo with the ground found in it.

    outside is the ground around the piece, and ground all of it with the gaps and the
    seams along the piece. tone is how dark the ground is everywhere, distance how far a
    pixel is from that, alpha how much of a pixel is the piece, and rim where that is a
    mixture. doubtful are the spots that could be gaps all the same.
    """

    sheet: Sheet
    outside: Mask
    ground: Mask
    seams: Mask
    tone: Image.Image
    distance: Image.Image
    alpha: Image.Image
    rim: Mask
    doubtful: list[Spot]


def cut_out(photo: Image.Image, *, longest: int, way: Way = USUAL) -> CutOut:
    """Cut the piece out of a photo.

    Args:
        photo: An RGB picture.
        longest: How many pixels the longer side of the cut-out has at most.
        way: USUAL, or OPEN for a piece whose gaps stayed closed, or PALE for one that
            lost some of itself with the ground.

    Returns:
        The piece, cropped to its box.
    """
    box, shadow = _look_over(photo)
    if box is not None and not _is_unfit(photo):
        sheet, scale = _enlarge(photo, box, longest)
        draft = _find_ground(sheet, shadow.resize(scale), way)
        box = above(draft.alpha, 40).getbbox()
        if box is not None and not _is_rough(draft):
            return CutOut(_clean_edge(draft).crop(box), is_rough=False)
    trimmed = _trim(photo, longest)
    picture = trimmed.convert("RGBA") if _has_ground(photo) else _lift(trimmed)
    return CutOut(picture, is_rough=True)


def _trim(photo: Image.Image, longest: int) -> Image.Image:
    """Return a photo without the empty white around what it shows."""
    marks = _find_edges(invert(overlap(*photo.split())), EMPTY)
    trimmed = photo.crop(marks.getbbox())
    trimmed.thumbnail((longest, longest), Image.Resampling.LANCZOS)
    return trimmed


def _lift(photo: Image.Image) -> Image.Image:
    """Return all that a photo shows without its white ground, to stand on white again.

    What is nearly as light as the ground lets through what lies behind it: a shadow,
    glass, a gap. A light part of the piece itself is solid. It is known by its colour,
    and in a piece that is nearly white by the outline around it.
    """
    sheet = _read_sheet(_give_margin(photo))
    dark = invert(sheet.low)
    seen = above(dark, EMPTY)
    if rank(dark.histogram(seen), 0.5) <= PALE_TONE:
        solid = _fill(seen)
    else:
        solid = overlap(_fill(grow(shrink(above(sheet.tint, 12), 2), 2)), seen)
    light = dark.point(make_table(lambda tone: (tone - EMPTY / 2) * 4))
    alpha = join(light, solid)
    white = Image.new("L", alpha.size, 255)
    pure = [_unmix(channel, white, alpha) for channel in sheet.image.split()]
    lifted = Image.merge("RGBA", (*pure, alpha))
    return lifted.crop((MARGIN, MARGIN, MARGIN + photo.width, MARGIN + photo.height))


def _give_margin(photo: Image.Image) -> Image.Image:
    """Return a photo on a white page with a margin, in a width that masks can have."""
    size = (round_up(photo.width + 2 * MARGIN), photo.height + 2 * MARGIN)
    page = Image.new("RGB", size, "white")
    page.paste(photo, (MARGIN, MARGIN))
    return page


def _fill(mask: Mask) -> Mask:
    """Return a mask with all that lies inside its outline, which may have breaks."""
    return invert(_flood(invert(mask), MOST_BREAK))


def _look_over(photo: Image.Image) -> tuple[Box | None, Shadow]:
    """Find where in a photo a piece is, and the shadow under it, on a small copy."""
    factor = max(1, round(max(photo.size) / OVERVIEW))
    page = _give_margin(photo.reduce(factor))
    alpha, shadow = _find_outline(_read_sheet(page))
    box = above(alpha, 60).getbbox()
    if box is not None:
        left, top, right, bottom = ((edge - MARGIN) * factor for edge in box)
        box = (left, top, right, bottom)
    return box, shadow.resize(factor)


def _find_outline(sheet: Sheet) -> tuple[Image.Image, Shadow]:
    """Find the outline of a piece, and the shadow that goes with it.

    Each needs the other: a light part is a gap when it has the tone of the shadow, and
    the shadow is thrown by the piece with its gaps. So it is measured without a gap and
    with every light part as one, and the better shadow tells which of them are gaps.
    """
    lines = _find_edges(sheet.grain, 2)
    sure = join(lines, above(sheet.dark, 100), above(sheet.hue, 9))
    calm = overlap(up_to(sheet.grain, 5), up_to(sheet.dark, 100), up_to(sheet.tint, 24))
    ground = grow(_flood(invert(sure), 1), 2, within=calm)
    distance = invert(sheet.low)
    light = overlap(up_to(sheet.dark, 80), up_to(sheet.grain, 4))
    fair = overlap(light, up_to(sheet.tint, 14), grow(invert(ground), 40))
    spots = find_parts(overlap(light, up_to(sheet.tint, 12), invert(ground)))
    spots = [part for part in spots if part.area >= 8]

    def open_up(gaps: list[Part]) -> tuple[Mask, Image.Image]:
        wide = grow(draw_parts(gaps, ground.size), 1, within=up_to(sheet.dark, 80))
        shown = join(ground, wide)
        return shown, _soften(distance, shown, radius=2, floor=3)[0]

    def fit(gaps: list[Part], trusted: Mask = fair) -> tuple[Shadow, Image.Image]:
        shown, alpha = open_up(gaps)
        zone = overlap(fair, trusted, shrink(shown, 1))
        return _fit_shadow(sheet.dark, alpha, zone), alpha

    closed, alpha = fit([])
    opened, thrower = fit(spots)
    shadow = min(closed, opened)
    for _ in range(2):
        off = ImageChops.difference(sheet.dark, _throw(thrower, shadow))
        gaps = [part for part in spots if _is_within(part, off, 8, 16)]
        off = ImageChops.difference(sheet.dark, _throw(open_up(gaps)[1], shadow))
        shadow, alpha = fit(gaps, up_to(off, max(5, round(3 * shadow.error))))
    return alpha, shadow


def _is_within(part: Part, image: Image.Image, middle: int, high: int) -> bool:
    """Return whether the middle and the highest tones in a part are at most these."""
    box, mask = crop_part(part, 1)
    tones = image.crop(box).histogram(find_core(mask))
    return rank(tones, 0.5) <= middle and rank(tones, 0.85) <= high


def _enlarge(photo: Image.Image, box: Box, longest: int) -> tuple[Sheet, float]:
    """Return the box of a photo at its final size with a margin, and its scale."""
    left, top, right, bottom = box
    scale = min(1.0, longest / max(right - left, bottom - top))
    width = round_up(round((right - left) * scale) + 2 * MARGIN)
    height = round((bottom - top) * scale) + 2 * MARGIN
    border = ceil((2 * MARGIN + 8) / scale)
    left, top = left + border - MARGIN / scale, top + border - MARGIN / scale
    image = ImageOps.expand(photo, border, "white").resize(
        (width, height),
        Image.Resampling.LANCZOS,
        box=(left, top, left + width / scale, top + height / scale),
    )
    return _read_sheet(image), scale


def _read_sheet(image: Image.Image) -> Sheet:
    red, green, blue = image.split()
    low, high = overlap(red, green, blue), join(red, green, blue)
    dark = invert(image.convert("L"))
    smooth = dark.filter(ImageFilter.GaussianBlur(1))
    tint = ImageChops.subtract(high, low)
    return Sheet(
        image=image,
        low=low,
        high=high,
        dark=dark,
        tint=tint,
        hue=tint.filter(ImageFilter.BoxBlur(2)),
        grain=ImageChops.difference(dark, dark.filter(ImageFilter.BoxBlur(1))),
        line=ImageChops.difference(smooth, smooth.filter(ImageFilter.BoxBlur(3))),
    )


def _find_edges(image: Image.Image, limit: int) -> Mask:
    """Return where a line or a grain is, without the single specks that noise makes."""
    marks = above(image, limit)
    return overlap(marks, above(marks.filter(ImageFilter.BoxBlur(2)), 39))


def _flood(free: Mask, ball: int) -> Mask:
    """Return what a ball reaches that rolls through a mask from the edge of it."""
    parts = find_parts(shrink(free, ball))
    outer = [part for part in parts if _is_at_edge(part.box, free.size)]
    return grow(draw_parts(outer, free.size), ball + 1, within=free)


def _is_at_edge(box: Box, size: tuple[int, int]) -> bool:
    """Return whether a box touches the edge of a picture of this size."""
    return 0 in box[:2] or box[2] == size[0] or box[3] == size[1]


def _soften(
    distance: Image.Image, ground: Mask, *, radius: int = 3, floor: int = 2
) -> tuple[Image.Image, Mask]:
    """Return how much of each pixel is the piece, and the rim where that is a mixture.

    A pixel at the rim is as much of the piece as it is far from the tone of the ground,
    beside the farthest pixel near it.
    """
    rim = take_away(grow(ground, radius), ground)
    far = ImageChops.subtract(distance, Image.new("L", distance.size, floor))
    share = ImageMath.lambda_eval(
        lambda v: v["convert"](v["far"] * 255 / v["max"](v["most"], 1), "L"),
        far=far,
        most=find_highest(far, radius),
    )
    return Image.composite(share, invert(ground), rim), rim


def _throw(alpha: Image.Image, shadow: Shadow) -> Image.Image:
    """Return how dark the shadow of a piece makes the ground."""
    page = Image.new("L", alpha.size)
    if shadow.strength:
        blurred = alpha.filter(ImageFilter.GaussianBlur(shadow.blur))
        page.paste(blurred, (round(shadow.right), round(shadow.down)))
    return page.point(make_table(lambda tone: tone * shadow.strength))


class _Fitter:
    """Tries shadows on the tones of the ground, at some thousand points of it.

    For a blur and a move, the strength that fits best follows from the least squares.
    """

    def __init__(
        self, dark: Image.Image, alpha: Image.Image, zone: Mask, points: int
    ) -> None:
        places = [place for place, value in enumerate(zone.tobytes()) if value]
        places = places[:: max(1, len(places) // points)]
        self.alpha = alpha
        self.tried: dict[tuple[float, float, float], Shadow] = {}
        self.blurred: dict[float, Image.Image] = {}
        self.is_blind = len(places) < 40
        if not self.is_blind:
            self.pick = itemgetter(*places)
            self.tones = self.pick(dark.tobytes())
            self.energy = sumprod(self.tones, self.tones)
            self.none = Shadow(error=sqrt(self.energy / len(places)))

    def try_out(self, blur: float, right: float, down: float) -> Shadow:
        """Return the shadow with this blur and move that fits the ground best."""
        key = (blur, right, down)
        if key not in self.tried:
            if blur not in self.blurred:
                self.blurred[blur] = self.alpha.filter(ImageFilter.GaussianBlur(blur))
            page = Image.new("L", self.alpha.size)
            page.paste(self.blurred[blur], (round(right), round(down)))
            shade = self.pick(page.tobytes())
            square, shared = sumprod(shade, shade), sumprod(shade, self.tones)
            strength = min(0.6, max(0.05, shared / square)) if square else 0.0
            rest = self.energy - 2 * strength * shared + strength**2 * square
            error = sqrt(max(0.0, rest) / len(self.tones))
            self.tried[key] = Shadow(error, strength, *key)
        return self.tried[key]

    def climb(self, best: Shadow, step: int, factors: tuple[float, ...]) -> Shadow:
        """Change a shadow little by little for as long as that makes it better."""
        while step:
            _, _, blur, right, down = best
            near = [
                self.try_out(blur, right + across, down + along)
                for across, along in product((-step, 0, step), repeat=2)
            ]
            near += [
                self.try_out(round(blur * factor, 2), right, down)
                for factor in factors
                if 0.5 < blur * factor < 14
            ]
            better = min(near)
            if better.error < best.error * 0.9995:
                best = better
            else:
                step //= 2
        return best


def _fit_shadow(dark: Image.Image, alpha: Image.Image, zone: Mask) -> Shadow:
    """Return the shadow that explains the ground best, none when none does.

    It is looked for at half the size first, from many starts.
    """
    factors = (0.8, 0.9, 1.12, 1.25)
    half = _build_half(dark, alpha, zone, points=2500)
    if half.is_blind:
        return Shadow()
    if max(half.tones) < 5:
        return half.none
    starts = sorted(
        half.try_out(blur, right, down)
        for blur, right, down in product((1.0, 2.0, 3.2), (-6, -3, 0, 3, 6), (0, 3, 6))
    )
    best = min(half.climb(start, 2, factors) for start in starts[:2])
    whole = _Fitter(dark, alpha, zone, points=4000)
    start = whole.try_out(round(best.blur * 2, 2), best.right * 2, best.down * 2)
    best = whole.climb(start, 1, factors)
    return best if best.error < whole.none.error * 0.775 else whole.none


def _build_half(
    dark: Image.Image, alpha: Image.Image, zone: Mask, *, points: int
) -> _Fitter:
    """Return a fitter that works at half the size."""
    whole = above(zone.reduce(2), 254)
    return _Fitter(pad(dark.reduce(2)), pad(alpha.reduce(2)), pad(whole), points)


def _find_ground(sheet: Sheet, shadow: Shadow, way: Way) -> Draft:
    """Find the ground with a ball that rolls in from the edge of the photo.

    Where it rolls into a pale piece, the photo is darker than the shadow can make it.
    A larger ball is tried then, which stays out of narrow places.
    """
    drafts = []
    for ball in way.balls:
        draft = _draw_draft(sheet, shadow, way, ball)
        drafts.append((_measure_leaks(draft), ball, draft))
        if not drafts[-1][0]:
            break
    return min(drafts, key=itemgetter(0, 1))[2]


def _measure_leaks(draft: Draft) -> int:
    """Return how many pixels of the ground are too dark for it, in larger patches."""
    off = ImageChops.subtract(draft.sheet.dark, draft.tone)
    off = ImageChops.subtract(off, draft.tone.point(make_table(lambda tone: tone / 6)))
    patches = find_parts(shrink(overlap(above(off, 4), draft.outside), 5))
    return sum(
        part.area
        for part in patches
        if part.area >= 150 and not _is_within(part, off, 9, 14)
    )


def _draw_draft(sheet: Sheet, shadow: Shadow, way: Way, ball: int) -> Draft:
    """Find the ground on a sheet, with a ball of this size."""
    deepest = round(shadow.strength * 280) + 10
    free = overlap(
        up_to(sheet.grain, 5), up_to(sheet.tint, 14), up_to(sheet.dark, deepest)
    )
    bend = round(shadow.strength * 122 / max(1.0, shadow.blur) ** 2)
    lines = join(_find_edges(sheet.line, 1 + bend), above(sheet.hue, 5))
    room = take_away(free, lines)
    outside = _flood(room, ball)
    outside = share_out(free, outside, take_away(room, outside), CREEP)
    distance = invert(sheet.low)
    parts = [part for part in find_parts(take_away(free, outside)) if part.area >= 12]
    parts.sort(key=lambda part: -part.area)
    spots = [_look_at(part, sheet, distance, outside) for part in parts[:MOST_SPOTS]]

    def open_up(gaps: list[Spot]) -> Mask:
        wide = grow(draw_parts([gap.part for gap in gaps], free.size), 1, within=free)
        return join(outside, wide)

    def shade(gaps: list[Spot]) -> Image.Image:
        return _throw(_soften(distance, open_up(gaps))[0], shadow)

    likely = [spot for spot in spots if spot.tint <= 6 and spot.step >= 34]
    gaps = _find_gaps(likely, sheet, shade(likely), 1.7 * way.slack)
    for _ in range(2):
        before = gaps
        shadow = _refine(shadow, sheet, distance, open_up(gaps))
        closed = [spot for spot in likely if spot not in gaps]
        gaps = _find_gaps(gaps, sheet, shade(gaps), way.slack)
        gaps += _find_gaps(closed, sheet, shade(likely), way.slack)
        if set(gaps) == set(before):
            break
    gaps += _find_company(spots, gaps)
    tone, ground = shade(gaps), open_up(gaps)
    seams = _find_seams(sheet, tone, ground)
    ground = join(ground, seams)
    distance = _measure_distance(sheet, tone)
    alpha, _ = _soften(distance, ground)
    ground = join(ground, draw_parts(_find_crumbs(alpha, distance), free.size))
    alpha, rim = _soften(distance, ground)
    doubtful = [spot for spot in spots if spot not in gaps and _is_doubtful(spot)]
    return Draft(sheet, outside, ground, seams, tone, distance, alpha, rim, doubtful)


def _find_seams(sheet: Sheet, tone: Image.Image, ground: Mask) -> Mask:
    """Return the white line that many photos have between a piece and its shadow.

    It is no darker than the ground can be there, and thin, with the dark of the piece
    right behind it. The ground comes into it from its side.
    """
    darker = ImageChops.subtract(sheet.dark, tone)
    light = take_away(overlap(up_to(darker, 6), up_to(sheet.tint, 8)), ground)
    thin = take_away(light, grow(shrink(light, 4), 5))
    body = grow(shrink(above(darker, 40), 3), 3)
    line = overlap(thin, grow(body, SEAM))
    return take_away(grow(ground, SEAM, within=join(ground, line)), ground)


def _refine(
    shadow: Shadow, sheet: Sheet, distance: Image.Image, ground: Mask
) -> Shadow:
    """Return the shadow fitted again to the ground as it is known now."""
    if not shadow.strength:
        return shadow
    alpha, _ = _soften(distance, ground)
    zone = overlap(up_to(sheet.tint, 10), shrink(ground, 2))
    half = _build_half(sheet.dark, alpha, zone, points=6000)
    if half.is_blind:
        return shadow
    _, _, blur, right, down = shadow.resize(1 / 2)
    start = half.try_out(round(blur, 2), round(right), round(down))
    return half.climb(start, 1, (0.94, 1.06)).resize(2)


def _measure_distance(sheet: Sheet, tone: Image.Image) -> Image.Image:
    """Return how far each pixel is from the tone that the ground has there."""
    ground = invert(tone)
    return join(
        ImageChops.difference(sheet.high, ground),
        ImageChops.difference(ground, sheet.low),
    )


def _look_at(part: Part, sheet: Sheet, distance: Image.Image, outside: Mask) -> Spot:
    """Return what a light part looks like by itself, whatever the shadow does."""
    box, mask = crop_part(part, 5)
    core = find_core(mask)
    near = grow(mask, 2)
    rim = take_away(grow(near, 1), near)
    solid = take_away(rim, outside.crop(box))
    steps = distance.crop(box).histogram(solid)
    dark, tint, grain = (
        image.crop(box).histogram(core)
        for image in (sheet.dark, sheet.tint, sheet.grain)
    )
    return Spot(
        part=part,
        box=box,
        core=core,
        open=1 - count(solid) / max(1, count(rim)),
        dark=rank(dark, 0.5),
        dark_high=rank(dark, 0.9),
        tint=rank(tint, 0.5),
        tint_high=rank(tint, 0.9),
        grain=sum(tone * number for tone, number in enumerate(grain)) / sum(grain),
        step=rank(steps, 0.5),
        step_low=rank(steps, 0.25),
    )


def _find_gaps(
    spots: list[Spot], sheet: Sheet, tone: Image.Image, slack: float
) -> list[Spot]:
    """Return the spots through which the ground shows, if this is its tone."""
    darker = ImageChops.subtract(sheet.dark, tone)
    lighter = ImageChops.subtract(tone, sheet.dark)
    shaded = above(tone, 7)
    for spot in spots:
        zone = overlap(spot.core, shaded.crop(spot.box))
        spot.is_known = count(zone) >= 25
        zone = zone if spot.is_known else spot.core
        tones = darker.crop(spot.box).histogram(zone)
        spot.darker, spot.darker_high = rank(tones, 0.5), rank(tones, 0.9)
        tones = lighter.crop(spot.box).histogram(zone)
        spot.lighter, spot.lighter_high = rank(tones, 0.5), rank(tones, 0.9)
    return [spot for spot in spots if _is_gap(spot, slack)]


def _is_gap(spot: Spot, slack: float) -> bool:
    """Return whether the ground shows through a spot.

    One with a sharp step around it may be further off.
    """
    grain = 1.7 if spot.part.area < 120 else 1.3 if spot.tint < 6 else 1.1
    if not spot.fits(tint_high=11, grain=grain):
        return False
    if spot.step_low < 18 / slack:
        return False
    slack *= min(1.6, max(1.0, spot.step_low / 60))
    if spot.is_known:
        return spot.fits(
            darker=8 * slack,
            darker_high=12 * slack,
            lighter=6 * slack,
            lighter_high=11 * slack,
        )
    return spot.step_low >= 40 / slack and spot.fits(
        dark=4 * slack,
        dark_high=9 * slack,
        darker=5 * slack,
        lighter=8 * slack,
        tint_high=6 if spot.step >= 120 else 4,
    )


def _is_doubtful(spot: Spot) -> bool:
    """Return whether a spot that stays closed could be a gap all the same.

    One as even as the ground may have a softer step around it.
    """
    is_even = spot.fits(tint=1, tint_high=3, grain=0.3)
    return (
        spot.part.area >= 60
        and spot.step >= (34 if is_even else 60)
        and spot.fits(tint=4, tint_high=6, grain=1)
        and spot.fits(darker=9, darker_high=16, lighter=15, lighter_high=24)
    )


def _find_company(spots: list[Spot], gaps: list[Spot]) -> list[Spot]:
    """Return the spots of a lattice that are gaps because the others around are."""
    inner = [spot for spot in spots if spot.part.area >= 40 and spot.open < 0.2]
    sizes = sorted(spot.part.area for spot in inner if spot in gaps)
    share = len(sizes) / max(1, len(inner))
    if len(sizes) < 12 or share < 0.4:
        return []
    usual = 2 * sizes[len(sizes) // 2]
    grain = 3 if share >= 0.6 else 1.7
    return [
        spot
        for spot in spots
        if spot not in gaps
        and spot.step >= 45
        and spot.step_low >= (30 if spot.part.area <= usual else 55)
        and spot.fits(tint=8, tint_high=13, grain=grain, darker=14)
    ]


def _find_crumbs(alpha: Image.Image, distance: Image.Image) -> list[Part]:
    """Return the loose bits that are no piece: lone specks and pale scraps of ground.

    A dark speck with something right beside it can be the link of a chain.
    """
    solid = above(alpha, 40)
    parts = find_parts(solid)
    largest = max((part.area for part in parts), default=0)

    def is_alone(part: Part) -> bool:
        box, mask = crop_part(part, 5)
        return count(overlap(grow(mask, 4), solid.crop(box))) == part.area

    return [
        part
        for part in parts
        if part.area < min(20, largest)
        and is_alone(part)
        or part.area < largest / 100
        and _is_within(part, distance, 69, 255)
    ]


def _clean_edge(draft: Draft) -> Image.Image:
    """Return the piece with the ground taken out of the colours along its rim."""
    ground = invert(draft.tone)
    channels = [
        Image.composite(_unmix(channel, ground, draft.alpha), channel, draft.rim)
        for channel in draft.sheet.image.split()
    ]
    return Image.merge("RGBA", (*channels, draft.alpha))


def _unmix(mixed: Image.Image, ground: Image.Image, alpha: Image.Image) -> Image.Image:
    """Return one channel of a piece without the ground that is mixed into it."""
    return ImageMath.lambda_eval(
        lambda v: v["convert"](
            v["max"](
                v["ground"]
                - (v["ground"] - v["mixed"]) * 255 / v["max"](v["alpha"], 40),
                0,
            ),
            "L",
        ),
        mixed=mixed,
        ground=ground,
        alpha=alpha,
    )


def _is_unfit(photo: Image.Image) -> bool:
    """Return whether the ground is no plain white, or the photo cuts the piece off."""
    return any(
        rank(tones, 0.4) < 251 or sum(tones[:235]) > sum(tones) * 0.015
        for tones in _read_rim(photo)
    )


def _has_ground(photo: Image.Image) -> bool:
    """Return whether a photo shows a ground of its own, such as a room."""
    tones = [sum(numbers) for numbers in zip(*_read_rim(photo), strict=True)]
    return rank(tones, 0.25) < 251


def _read_rim(photo: Image.Image) -> list[list[int]]:
    """Return how often each tone stands along each of the four sides of a photo."""
    width, height = photo.size
    sides = (
        (0, 0, width, 2),
        (0, height - 2, width, height),
        (0, 0, 2, height),
        (width - 2, 0, width, height),
    )
    return [photo.crop(side).convert("L").histogram() for side in sides]


def _is_rough(draft: Draft) -> bool:
    """Return whether a person would see something wrong with a cut-out.

    stray is what went with the ground and has another tone, doubt what stayed and could
    be a gap, and slits the ground that shows between bars too close for the ball.
    """
    sheet = draft.sheet
    piece = above(draft.alpha, 127)
    box, area = piece.getbbox(), count(piece)
    off = ImageChops.difference(sheet.dark, draft.tone)
    plain = shrink(take_away(draft.ground, draft.seams), 1)
    stray = count(overlap(above(off, 10), plain))
    doubt = sum(spot.part.area for spot in draft.doubtful)
    light = overlap(up_to(off, 14), up_to(sheet.tint, 8), above(draft.alpha, 200))
    slits = count(overlap(light, above(sheet.grain, 12)))
    return (
        box is None
        or _is_at_edge(box, piece.size)
        or stray > area * MOST_STRAY
        or doubt > area * MOST_DOUBT
        or slits > area * MOST_SLITS
        or _measure_faint(draft.distance, draft.ground) > MOST_FAINT
        or _has_bar(draft)
        or _is_floating(above(draft.alpha, 40))
    )


def _measure_faint(distance: Image.Image, ground: Mask) -> float:
    """Return the share of the outline where a piece hardly differs from the ground."""
    rim = take_away(grow(ground, 1), ground)
    faint = overlap(rim, up_to(find_highest(distance, 2), 10))
    return count(faint) / max(1, count(rim))


def _has_bar(draft: Draft) -> bool:
    """Return whether a straight grey bar crosses the ground, as the edge of a shelf."""
    sheet = draft.sheet
    width, height = draft.ground.size
    grey = overlap(
        up_to(sheet.grain, 2),
        up_to(sheet.tint, 10),
        above(sheet.dark, 14),
        up_to(sheet.dark, 190),
        above(draft.alpha, 200),
    )
    for part in find_parts(grey):
        runs = [run for run in part.runs if run[2] - run[1] >= max(width, height) // 7]
        if 3 <= len(runs) <= height // 14:
            _, left, right = max(runs, key=lambda run: run[2] - run[1])
            sides = [
                draft.ground.crop((left, y, right, y + 1))
                for y in (runs[0][0] - 6, runs[-1][0] + 6)
            ]
            if all(count(side) >= (right - left) * 0.6 for side in sides):
                return True
    return False


def _is_floating(piece: Mask) -> bool:
    """Return whether something hangs above the floor, or a line of text below it."""
    parts = find_parts(piece)
    largest = max((part.area for part in parts), default=0)
    boxes = [part.box for part in parts if part.area >= largest / 250]
    top = min(box[1] for box in boxes)
    floor = max(box[3] for box in boxes)
    return any(floor - box[3] > (floor - top) * MOST_LIFTED for box in boxes)
