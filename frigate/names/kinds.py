"""Which labels can mean the same one.

A model may take somebody's dog for a cat the next time, but it's still called the same.
The web app has the same lists in web/src/lib/paths/kinds.ts.
"""

PEOPLE = "people"
VEHICLES = "vehicles"

LABELS: dict[str, tuple[str, ...]] = {
    PEOPLE: ("person", "face", "baby", "baby_stroller"),
    VEHICLES: (
        *("car", "vehicle", "truck", "van", "bus", "school_bus", "garbage_truck"),
        *("motorcycle", "bicycle", "rickshaw", "train", "boat", "airplane"),
        "license_plate",
    ),
    "animals": (
        *("animal", "bird", "cat", "dog", "horse", "sheep", "cow", "goat"),
        *("elephant", "bear", "zebra", "giraffe", "kangaroo", "deer", "fox"),
        *("squirrel", "rabbit", "raccoon", "skunk", "possum", "rodent"),
    ),
}

_KINDS = {label: kind for kind, labels in LABELS.items() for label in labels}


def kind_of(label: str) -> str:
    """Tell what something is, which is its label if it's nothing of the above."""
    return _KINDS.get(label, label)


def labels_of(kind: str) -> tuple[str, ...]:
    """Tell what a model may call something of this kind."""
    return LABELS.get(kind, (kind,))
