from typing import Any

ENTRANCE: dict[str, Any] = {
    "id": "entrance",
    "wall": "entrance",
    "name": "Entrance",
    "title": "A museum where everything is for sale.",
    "text": "Admission is free, it never closes, and you may take anything home.",
    "alt": (
        "A cream gallery wall with a bronze stag on a plinth beside a doorway into "
        "a brown room"
    ),
    "place": {"left": 16.5, "top": 19, "width": 37},
    "exhibits": [{"slug": "stag-on-rock", "left": 60.4, "top": 65, "width": 6.5}],
}

ROOMS: list[dict[str, Any]] = [
    {
        "id": "bronze-hall",
        "wall": "hall",
        "name": "Bronze hall",
        "numeral": "I",
        "title": "The bronze hall",
        "text": (
            "Start here. Animals, goddesses and a few people who never existed, all "
            "in bronze, so all heavier than they look."
        ),
        "alt": (
            "A brown gallery wall with three bronzes on plinths, a stag, a heron and "
            "a small Diana, beside a doorway into an orange room"
        ),
        "place": {"left": 16.5, "top": 23, "width": 18},
        "exhibits": [
            {"slug": "stag-on-rock", "left": 40.35, "top": 64, "width": 6},
            {"slug": "standing-heron", "left": 50, "top": 64, "width": 6},
            {"slug": "diana-the-huntress-2", "left": 59.65, "top": 64, "width": 6},
        ],
        "also": ["seated-greyhound", "standing-bull"],
        "also_label": "Also in the hall",
        "category": "bronze",
        "more": "All bronze",
    },
    {
        "id": "foundry",
        "wall": "foundry",
        "name": "Foundry",
        "numeral": "II",
        "title": "The foundry",
        "text": (
            "Nothing in the hall began as metal. It began as wax, and the method has "
            "barely changed in five thousand years."
        ),
        "alt": "An empty burnt orange gallery wall beside a doorway into a blue room",
        "place": {"left": 16.5, "top": 23, "width": 18},
        "steps": [
            {
                "name": "Wax",
                "photo": "wax",
                "text": (
                    "A wax copy of the figure is coated in a ceramic shell, then "
                    "fired until the wax runs out and leaves a hollow mould."
                ),
                "alt": (
                    "A dark red wax model of a heron on a foundry workbench, with "
                    "wax rods attached"
                ),
                "left": 37,
                "top": 15,
                "width": 9.4,
            },
            {
                "name": "Bronze",
                "photo": "pour",
                "text": (
                    "Molten bronze is poured into the shell. Once it cools the shell "
                    "is broken away and the seams are chased by hand."
                ),
                "alt": "Molten bronze poured from a crucible into ceramic shell moulds",
                "left": 47.6,
                "top": 15,
                "width": 9.4,
            },
            {
                "name": "Patina",
                "photo": "patina",
                "text": (
                    "The surface is coloured with heat and chemicals, then rubbed "
                    "back on the high points and sealed with wax."
                ),
                "alt": "Brown patina on the drapery of a bronze figure, seen close",
                "left": 58.2,
                "top": 15,
                "width": 9.4,
            },
        ],
        "post": "how-a-bronze-is-cast",
        "more": "How a bronze is cast, in the Journal",
    },
    {
        "id": "glass-room",
        "wall": "glass",
        "name": "Glass room",
        "numeral": "III",
        "title": "The glass room",
        "text": (
            "The one room where we keep the lights low. Stained glass in the Tiffany "
            "style, cameo vases, glass in the Murano style. We say style because "
            "that is what it is."
        ),
        "alt": (
            "A deep blue gallery wall with a lit stained glass lamp, a cameo vase "
            "and a glass bull on an oak console, a tall glass totem on a plinth, and "
            "a door open to a garden"
        ),
        "place": {"left": 15.8, "top": 13, "width": 14.5},
        "exhibits": [
            {
                "slug": "tiffany-style-table-lamp-6",
                "left": 35.8,
                "bottom": 28,
                "width": 8,
            },
            {
                "slug": "cameo-glass-vase-blue-flowers",
                "left": 45,
                "bottom": 48,
                "width": 8,
            },
            {
                "slug": "murano-style-charging-bull-2",
                "left": 55,
                "bottom": 50,
                "width": 7.4,
            },
            {
                "slug": "murano-style-glass-totem",
                "left": 67.15,
                "top": 66,
                "width": 5.5,
            },
        ],
        "also": ["murano-style-glass-school-of-fish"],
        "also_label": "Also in the glass room",
        "category": "glass",
        "more": "All glass",
    },
    {
        "id": "garden",
        "wall": "garden",
        "name": "Garden",
        "numeral": "IV",
        "title": "The garden",
        "text": (
            "Step outside. Fountains, urns and benches in bronze, cast iron and "
            "marble, made to be rained on."
        ),
        "alt": (
            "A sage green garden wall with a climbing rose, a bronze heron at a "
            "small pond and a tall bronze two-tier fountain, beside a doorway into "
            "a dark red room"
        ),
        "place": {"left": 52.5, "top": 5, "width": 32},
        "shade": True,
        "exhibits": [
            {"slug": "heron-fountain-3", "left": 42.3, "top": 68.5, "width": 6.8},
            {"slug": "two-tier-fountain", "left": 58.4, "top": 68.5, "width": 6.8},
        ],
        "also": ["garden-bench-green-patina", "sundial-on-stand"],
        "also_label": "Also in the garden",
        "category": "garden",
        "more": "The whole garden",
    },
    {
        "id": "cabinet",
        "wall": "cabinet",
        "name": "Cabinet",
        "numeral": "V",
        "title": "The cabinet of curiosities",
        "text": (
            "Things that fit in no other room and that we could not leave behind: a "
            "diver’s helmet, a mammoth’s skull, a skeleton deep in thought. And the "
            "bulldog. Nobody has explained the bulldog."
        ),
        "alt": (
            "A dark red gallery wall with a copper diving helmet, a small bronze "
            "skeleton and a mammoth skull with tusks on an oak sideboard, a gold "
            "bulldog in sunglasses on the floor and a brass telescope on a tripod, "
            "beside a doorway into a cream room"
        ),
        "place": {"left": 16.5, "top": 7, "width": 43},
        "exhibits": [
            {
                "slug": "diving-helmet-copper-finish",
                "left": 23.1,
                "top": 46,
                "width": 7.4,
            },
            {"slug": "skeleton-thinker", "left": 40.6, "top": 65.5, "width": 7.4},
            {
                "slug": "mammoth-skull-with-tusks",
                "left": 50.4,
                "top": 65.5,
                "width": 7.4,
            },
            {
                "slug": "brass-telescope-on-stand-2",
                "left": 66,
                "bottom": 33.5,
                "width": 7.4,
            },
            {
                "slug": "bulldog-in-sunglasses",
                "left": 60.65,
                "bottom": 81,
                "width": 5.5,
            },
        ],
        "also": [
            "brass-sundial-compass",
            "skeleton-holding-a-skull",
            "pair-of-elephant-bookends",
        ],
        "also_label": "Also in the cabinet",
        "category": "curiosities",
        "more": "All curiosities",
    },
]

EXIT: dict[str, Any] = {
    "id": "exit",
    "wall": "entrance",
    "name": "The shop",
    "title": "Exit through the shop.",
    "text": "In other museums that is the cynical part. Here it is the whole idea.",
    "alt": "A cream gallery wall beside a doorway open to a sunlit cobbled street",
    "place": {"left": 16.5, "top": 20, "width": 48},
}
