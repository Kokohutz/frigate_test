"""What devices and the GPU at Modal tell about pictures and words, as they send it."""

import base64
import binascii
from typing import Annotated

from pydantic import AfterValidator, Field

from frigate.pictures.meaning import is_valid


def _check(text: str) -> str:
    try:
        numbers = base64.b64decode(text, validate=True)
    except binascii.Error as e:
        raise ValueError("These aren't numbers in Base64") from e

    if not is_valid(numbers):
        raise ValueError("It takes 768 numbers, a signed byte each")

    return text


Numbers = Annotated[str, Field(max_length=1024), AfterValidator(_check)]


def unpack(numbers: str | None) -> bytes | None:
    """Get the bytes of numbers that were checked already."""
    return None if numbers is None else base64.b64decode(numbers)
