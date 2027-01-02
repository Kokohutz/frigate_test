"""What can be told about the looks of vehicles and animals."""

COLOR = "vehicle_color"
TYPE = "vehicle_type"
ANIMAL = "animal"

# Each of them is only in one of the lists. The web app has the same ones in
# web/src/lib/looks.ts
LOOKS: dict[str, tuple[str, ...]] = {
    COLOR: (
        *("black", "white", "gray", "red", "blue", "green"),
        *("yellow", "orange", "brown", "purple", "pink"),
    ),
    TYPE: ("car", "pickup", "van", "bus", "truck"),
    ANIMAL: (
        *("dog", "cat", "fox", "coyote", "bear", "bobcat", "deer", "boar", "raccoon"),
        *("skunk", "opossum", "groundhog", "squirrel", "chipmunk", "rabbit", "rat"),
        *("hedgehog", "bird", "duck", "chicken", "turkey", "horse", "cow", "sheep"),
        "goat",
    ),
}

GROUPS = {look: group for group, looks in LOOKS.items() for look in looks}
