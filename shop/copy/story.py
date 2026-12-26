from typing import Any

FOUNDERS = ("Aleksandar", "Aleksandar")
DESCRIPTION = (
    "An online shop for sculpture, run from Bulgaria by two founders who are both "
    "named Aleksandar. We choose every piece ourselves and deliver to most of the EU."
)
HERON = "standing-heron"
COCKATOOS = "pair-of-cockatoo-bookends"
TABLE_ALT = (
    "On a worn wooden table by a window stand a small bronze elephant, a bronze "
    "hippopotamus with open jaws, a lit stained glass lamp and a bronze pig beside "
    "the parcel it came in"
)
INSTEAD: list[dict[str, Any]] = [
    {
        "photo": "table-left",
        "alt": (
            "A small bronze elephant and a bronze hippopotamus with open jaws on a "
            "worn wooden table by a window"
        ),
        "lines": [
            {
                "title": "Instead of a gallery",
                "lead": "One question: would we give it room at home?",
                "text": "We look at every piece ourselves and answer yes or no.",
                "piece": "elephant-with-raised-trunk",
            },
            {
                "title": "Instead of a dealer",
                "lead": "The price, in the open.",
                "text": (
                    "VAT is in it. The size and the material stand beside it wherever "
                    "we have them on file."
                ),
                "piece": "hippopotamus-with-open-jaws",
            },
        ],
    },
    {
        "photo": "table-right",
        "alt": (
            "A lit stained glass lamp and a bronze pig, beside the parcel it came in, "
            "on the same table"
        ),
        "lines": [
            {
                "title": "Instead of a degree",
                "lead": "Plain words.",
                "text": "A lamp in the Tiffany style is not a Tiffany, and we say so.",
                "piece": "tiffany-style-dragonfly-table-lamp-red",
            },
            {
                "title": "Instead of carrying it home",
                "lead": "Delivery to your door in most of the EU.",
                "text": (
                    "The cost of delivery shows before you pay. A piece that arrives "
                    "damaged is replaced or refunded."
                ),
                "piece": "sitting-pig-eyes-closed",
                "links": [
                    {"name": "Countries and costs", "route": "shop:delivery"},
                    {"name": "Returns", "route": "shop:returns"},
                ],
            },
        ],
    },
]
CASTING_STORY = "how-a-bronze-is-cast"
CASTING_STEPS: list[dict[str, str]] = [
    {
        "title": "Wax",
        "text": (
            "A wax copy of the figure is coated in a ceramic shell, then fired "
            "until the wax runs out and leaves a hollow mould."
        ),
    },
    {
        "title": "Bronze",
        "text": (
            "Molten bronze is poured into the shell. Once it cools the shell "
            "is broken away and the seams are chased by hand."
        ),
    },
    {
        "title": "Patina",
        "text": (
            "The surface is coloured with heat and chemicals, then rubbed back "
            "on the high points and sealed with wax."
        ),
    },
]
