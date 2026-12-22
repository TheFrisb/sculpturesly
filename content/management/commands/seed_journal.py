from datetime import timedelta
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from catalog.models import Product, ProductVariant
from common.commands import attach_file
from content.models import Post, PostSection, Topic
from content.services import update_post_text

SEED_DIR = Path(__file__).resolve().parents[2] / "seed"

TOPICS = [
    ("Making", "How bronze is cast and glass is blown."),
    ("Care", "Keeping a piece well for decades."),
    ("Rooms", "Where a sculpture sits best."),
    ("Stories", "The subjects, from Diana to Tiffany."),
]
STORIES: list[dict[str, Any]] = [
    {
        "title": "How a bronze is *cast.*",
        "topic": "Making",
        "standfirst": (
            "From a wax model to a finished patina: the five slow steps behind "
            "every bronze on the site."
        ),
        "image": "pour.webp",
        "alt": "Molten bronze poured from a crucible into ceramic shell moulds",
        "days_ago": 2,
        "skus": ["TBB-23", "YY-1", "TBE-52", "TBB-156"],
        "sections": [
            {
                "text": (
                    "Lost-wax casting has barely changed in five thousand years. It "
                    "is slow, and no two casts come out quite alike, which is the "
                    "point. This is what happens between a sculptor’s model and the "
                    "piece on your table."
                ),
            },
            {
                "heading": "Wax",
                "text": (
                    "Every bronze starts as wax. A rubber mould is taken from the "
                    "sculptor’s original, and hot wax is brushed and poured into it "
                    "to make a hollow copy a few millimetres thick.\n\n"
                    "The wax is then worked by hand. Seams are removed, details are "
                    "sharpened, and wax rods are added that will later become the "
                    "channels the metal runs through. Whatever is in the wax ends up "
                    "in the bronze, fingerprints included, so this is where most of "
                    "the care goes."
                ),
            },
            {
                "heading": "Shell",
                "text": (
                    "The wax is dipped in liquid ceramic and dusted with sand, again "
                    "and again over several days, until it wears a shell about a "
                    "centimetre thick.\n\n"
                    "The shell goes into a kiln upside down. The wax melts and runs "
                    "out, which is where the name lost-wax comes from, and the heat "
                    "fires the shell hard enough to hold molten metal."
                ),
            },
            {
                "heading": "The pour",
                "text": (
                    "Bronze melts at around 950 °C and is poured hotter still. The "
                    "shells are heated first so the metal does not chill on its way "
                    "in, then the crucible is lifted and tipped by hand.\n\n"
                    "A small figure fills in seconds. Everything before this moment "
                    "takes weeks; the pour itself is over before the glow has faded."
                ),
                "quote": "No two casts come out quite alike, which is the *point.*",
            },
            {
                "heading": "Chasing",
                "text": (
                    "Once the metal has cooled, the shell is knocked away with "
                    "hammers. What comes out is rough: the channels are still "
                    "attached and the surface is a dull gold.\n\n"
                    "The channels are cut off and the marks they leave are chased, "
                    "which means re-cut and textured with small punches until they "
                    "vanish into the surface around them. On a figure like Diana the "
                    "Huntress, the curls of hair and the feathers of each arrow are "
                    "finished this way."
                ),
                "image": "diana-face.webp",
                "alt": "The head, shoulder and quiver of a bronze Diana",
                "caption": "Chased by hand: the hair and quiver of *Diana.*",
                "image_layout": PostSection.Layout.BESIDE,
            },
            {
                "heading": "Patina",
                "text": (
                    "Bare bronze is the colour of a new coin. The browns, greens and "
                    "blacks are patina: the metal is heated with a torch and brushed "
                    "with chemicals that react with the copper in it.\n\n"
                    "Layers are built up, rubbed back on the high points so the form "
                    "reads, and sealed with wax. The colour goes on changing slowly "
                    "for years, most of all where hands touch it."
                ),
                "image": "bronze-patina.webp",
                "alt": "Dark bronze drapery with lighter raised folds",
                "caption": "Rubbed back on the high points, dark in the folds.",
            },
        ],
    },
    {
        "title": "Why patina is never just *brown.*",
        "topic": "Making",
        "standfirst": (
            "Heat, chemistry and a rag: how a bronze gets its colour, and why it "
            "keeps changing for years."
        ),
        "image": "bronze-patina.webp",
        "alt": "Close view of the folds of a dark bronze figure",
        "days_ago": 6,
        "sections": [
            {
                "text": (
                    "Ask for a brown bronze and a foundry will ask which one. The "
                    "first patina goes on hot, with a torch in one hand and a brush "
                    "in the other, and every pass shifts the colour."
                ),
            },
            {
                "heading": "Three ingredients",
                "text": (
                    "- Heat opens the surface of the metal.\n"
                    "- A chemical wash reacts with the copper and leaves colour "
                    "behind.\n"
                    "- A rag takes it off again where the form should catch the light."
                ),
            },
            {
                "heading": "Why it keeps moving",
                "text": (
                    "Wax slows the reaction but never stops it. Air, light and the "
                    "oil of a hand all leave their mark, which is why an old bronze "
                    "is bright exactly where people have touched it."
                ),
            },
        ],
    },
    {
        "title": "A heron for the *pond.*",
        "topic": "Rooms",
        "standfirst": (
            "Where a garden sculpture sits best, what it should stand on and how "
            "close to the water."
        ),
        "image": "garden.webp",
        "alt": "A bronze heron fountain beside a small pond in a walled garden",
        "days_ago": 11,
        "skus": ["TBD-52"],
        "sections": [
            {
                "text": (
                    "A heron belongs at the edge of things: half in the planting, "
                    "half over the water. Put one in the middle of a lawn and it "
                    "looks lost."
                ),
            },
            {
                "heading": "Give it a footing",
                "text": (
                    "Bronze is heavy and soil moves. A paving slab set level under "
                    "the gravel keeps a tall, narrow figure upright through a wet "
                    "winter."
                ),
            },
        ],
    },
    {
        "title": "The hallway table, *solved.*",
        "topic": "Rooms",
        "standfirst": (
            "One piece, one lamp, nothing else: a short rule for the first surface "
            "a guest sees."
        ),
        "image": "hallway.webp",
        "alt": "A bronze stag on a console table under a round mirror",
        "days_ago": 17,
        "skus": ["YY-1"],
        "sections": [
            {
                "text": (
                    "The hallway table collects keys, post and whatever came home "
                    "last. A sculpture gives it a job. Choose one piece with a "
                    "strong outline, because it is seen in passing and from the "
                    "side."
                ),
            },
            {
                "heading": "Height before width",
                "text": (
                    "A piece about a third as tall as the mirror or picture above "
                    "it reads as part of the same arrangement. Anything smaller "
                    "looks like it was put down and forgotten."
                ),
            },
        ],
    },
    {
        "title": "Wax, twice a *year.*",
        "topic": "Care",
        "standfirst": (
            "What a bronze needs to stay as it left the foundry, and what to leave "
            "alone."
        ),
        "image": "diana-drapery.webp",
        "alt": "The drapery and bow hand of a bronze figure",
        "days_ago": 23,
        "sections": [
            {
                "text": (
                    "A bronze asks for very little. Dust it with a soft, dry brush, "
                    "and keep polish and household cleaners away from it: they "
                    "strip the patina that took a foundry days to build."
                ),
            },
            {
                "heading": "The one job",
                "text": (
                    "Rub in a thin coat of clear wax twice a year and buff it with "
                    "a cloth once it has dried. Outdoors, do it in spring and "
                    "autumn. Wax it and the patina stays even; leave it alone and "
                    "the weather slowly takes over, which some people prefer."
                ),
            },
        ],
    },
    {
        "title": "How to read a Tiffany *lamp.*",
        "topic": "Stories",
        "standfirst": (
            "Copper foil, hundreds of pieces of glass and an idea from 1890s New York."
        ),
        "image": "lamp.webp",
        "alt": "A stained glass table lamp glowing blue in a sitting room",
        "days_ago": 30,
        "sections": [
            {
                "text": (
                    "A Tiffany shade is a window bent into a dome. Each piece of "
                    "glass is cut by hand, wrapped at the edge in a ribbon of copper "
                    "foil and soldered to its neighbours."
                ),
            },
            {
                "heading": "Look at it switched off",
                "text": (
                    "Good glass has colour of its own in daylight. Lit from inside, "
                    "the same shade turns warmer and the solder lines draw the "
                    "pattern in black."
                ),
            },
        ],
    },
    {
        "title": "Diana, goddess of the *hunt.*",
        "topic": "Stories",
        "standfirst": (
            "Why sculptors have gone back to the huntress for two thousand years."
        ),
        "image": "spotlight.webp",
        "alt": "A bronze of Diana the Huntress on a table beside a window",
        "days_ago": 37,
        "skus": ["TBB-23"],
        "sections": [
            {
                "text": (
                    "Diana gives a sculptor everything at once: a figure in motion, "
                    "a bow, a quiver and cloth that has to look as if it moves. "
                    "Roman workshops carved her, and bronze founders have cast her "
                    "ever since."
                ),
            },
            {
                "heading": "At rest",
                "text": (
                    "She is usually shown mid-stride. The quieter versions, with "
                    "the bow unstrung and the quiver still full, are rarer and "
                    "easier to live with."
                ),
            },
        ],
    },
    {
        "title": "The colour inside Murano *glass.*",
        "topic": "Making",
        "standfirst": (
            "Why the red of a glass bull sits in the middle of the glass and not on "
            "its surface."
        ),
        "image": "bull.webp",
        "alt": "An orange Murano glass bull on a sideboard",
        "days_ago": 44,
        "skus": ["MG-75"],
        "sections": [
            {
                "text": (
                    "In the sommerso technique a core of coloured glass is dipped "
                    "into clear glass while both are still soft. The colour ends up "
                    "sealed inside, with a thick clear wall around it."
                ),
            },
            {
                "heading": "What to look for",
                "text": (
                    "Turn the piece in the light. The colour should float, with a "
                    "clean edge, and the clear glass around it should be free of "
                    "haze."
                ),
            },
        ],
    },
    {
        "title": "A desk needs one good *object.*",
        "topic": "Rooms",
        "standfirst": (
            "Not three small ones. How to choose the single piece a study is built "
            "around."
        ),
        "image": "study.webp",
        "alt": "A brass telescope on a tripod beside a writing desk",
        "days_ago": 51,
        "skus": ["IM-10"],
        "sections": [
            {
                "text": (
                    "A desk fills up by itself. The one object you choose for it "
                    "should be the opposite of everything else on it: heavy, "
                    "useless and good to look at while you think."
                ),
            },
            {
                "heading": "Brass and bronze",
                "text": (
                    "Both warm up under a lamp and neither minds being handled. An "
                    "instrument, a small animal or a pair of bookends does more for "
                    "a study than a shelf of ornaments."
                ),
            },
        ],
    },
]


class Command(BaseCommand):
    help = (
        "Create the journal's sample topics and stories with their sections, photos "
        "and pieces. A topic or story whose slug already exists is left as it is."
    )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        topics = {}
        for order, (name, text) in enumerate(TOPICS):
            topics[name], _ = Topic.objects.get_or_create(
                slug=slugify(name),
                defaults={"name": name, "text": text, "sortable_order": order},
            )
        created = []
        wanted: set[str] = set()
        for story in STORIES:
            slug = slugify(story["title"])
            if Post.objects.filter(slug=slug).exists():
                continue
            post = Post(
                title=story["title"],
                slug=slug,
                topic=topics[story["topic"]],
                standfirst=story["standfirst"],
                alt=story["alt"],
                published_at=timezone.now() - timedelta(days=story["days_ago"]),
            )
            attach_file(instance=post, path=SEED_DIR / story["image"])
            post.save()
            for order, row in enumerate(story["sections"]):
                fields = {key: value for key, value in row.items() if key != "image"}
                section = PostSection(post=post, sortable_order=order, **fields)
                if "image" in row:
                    attach_file(instance=section, path=SEED_DIR / row["image"])
                section.save()
            skus = story.get("skus", [])
            post.products.set(Product.objects.filter(variants__sku__in=skus))
            wanted.update(skus)
            update_post_text(post=post)
            created.append(slug)
        self.stdout.write(
            self.style.SUCCESS(f"Created: {', '.join(created) or 'nothing'}.")
        )
        found = ProductVariant.objects.filter(sku__in=wanted)
        if missing := wanted.difference(found.values_list("sku", flat=True)):
            self.stdout.write(
                self.style.WARNING(
                    f"Not in the catalogue: {', '.join(sorted(missing))}."
                )
            )
