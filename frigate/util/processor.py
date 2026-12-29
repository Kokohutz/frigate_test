"""What the processor of the server can do."""

import platform

from pydantic import BaseModel, Field

CPUINFO = "/proc/cpuinfo"

# libraries for faces, plates, search by words, classification and speech are
# built with these, and end the program at once without them
NEEDED_FOR_ENRICHMENTS = ("avx", "avx2")


class Processor(BaseModel):
    """The processor, as far as it decides what can run on it."""

    missing: list[str] = Field(
        description="Instructions that enrichments need, but the processor lacks"
    )


def missing_instructions(machine: str | None = None) -> list[str]:
    """Get the instructions that enrichments need, but this processor lacks.

    Only x86 has them. ARM uses its own ones, which are always there.
    """
    if (machine or platform.machine()).lower() not in ("x86_64", "amd64"):
        return []

    try:
        with open(CPUINFO) as f:
            for line in f:
                name, _, value = line.partition(":")
                if name.strip() == "flags":
                    flags = value.split()
                    return [i for i in NEEDED_FOR_ENRICHMENTS if i not in flags]
    except OSError:
        pass

    # nothing is known, so nothing is ruled out
    return []
