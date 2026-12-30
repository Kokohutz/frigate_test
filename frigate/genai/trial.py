"""Finds out with a small exam whether an AI provider can really do something."""

import io
import logging
import random
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from frigate.genai import GenAIClient
from frigate.genai.abilities import Ability, store
from frigate.genai.helped import HelpedClient

SPEECH = Path(__file__).with_name("speech.wav")
SPOKEN = {"red", "car", "waiting", "front", "door"}

READ = "There's a number in the picture. Answer only with this number."
WEATHER = "How warm is it in the garden right now? Use the tool to find out."
TOOL = {
    "type": "function",
    "function": {
        "name": "get_temperature",
        "description": "Get the temperature that a sensor measures right now.",
        "parameters": {
            "type": "object",
            "properties": {
                "place": {"type": "string", "description": "Where the sensor is"}
            },
            "required": ["place"],
        },
    },
}

# What servers answer if a model can't take what it got. Anything else, like a wrong key
# or no connection, says nothing about the model
CANT = re.compile(
    r"not support|unsupported|does ?n[o']t (have|accept)|image_url|modalit|multimodal"
    r"|not a (chat|vision) model|invalid content type|unknown variant",
    re.IGNORECASE,
)
MAX_DETAIL = 300


class Outcome(NamedTuple):
    works: bool
    # what the model has said
    said: str
    # why it doesn't work, if somebody knows
    detail: str
    seconds: float


class _Listener(logging.Handler):
    """Collects why a request failed, which clients only write into the log."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.thread = threading.get_ident()
        self.last = ""

    def emit(self, record: logging.LogRecord) -> None:
        if record.thread == self.thread:
            self.last = record.getMessage()


def try_ability(client: GenAIClient, ability: Ability) -> Outcome:
    """Let a provider do a small task that it can only do with an ability.

    The outcome is remembered for its model, unless somebody helps it to see, or the
    reason is something else, like a wrong key.

    Args:
        client: The provider
        ability: What to find out
    """
    exams: dict[Ability, Callable[[GenAIClient], tuple[bool, str]]] = {
        Ability.see: _see,
        Ability.tools: _use_tools,
        Ability.embed: _embed,
        Ability.hear: _hear,
    }
    listener = _Listener()
    log = logging.getLogger("frigate.genai")
    log.addHandler(listener)
    start = time.monotonic()

    try:
        works, said = exams[ability](client)
    except Exception as e:
        works, said = False, ""
        listener.last = listener.last or str(e) or type(e).__name__
    finally:
        log.removeHandler(listener)

    detail = "" if works else _clean(listener.last, client)
    is_helped = isinstance(client, HelpedClient) and ability is Ability.see

    # an answer that's wrong tells as much as a refusal, but no answer doesn't
    if not is_helped and (works or said or CANT.search(detail)):
        store.put(client.genai_config, ability, works)

    return Outcome(works, said[:MAX_DETAIL], detail, time.monotonic() - start)


def _clean(text: str, client: GenAIClient) -> str:
    """Shorten what a server has said, and leave out keys."""
    if key := client.genai_config.api_key:
        text = text.replace(str(key), "…")

    # servers repeat parts of a key that's wrong
    text = re.sub(r"\b(sk|key|AIza)[-\w*]{6,}", "…", text)
    return " ".join(text.split())[:MAX_DETAIL]


def _draw_number(number: str) -> bytes:
    picture = Image.new("RGB", (448, 256), (236, 238, 240))
    draw = ImageDraw.Draw(picture)
    draw.text((64, 72), number, (24, 40, 88), ImageFont.load_default(112))
    file = io.BytesIO()
    picture.save(file, "JPEG", quality=90)
    return file.getvalue()


def _draw_square() -> bytes:
    picture = Image.new("RGB", (256, 256), "white")
    ImageDraw.Draw(picture).rectangle((48, 48, 208, 208), "red")
    file = io.BytesIO()
    picture.save(file, "JPEG", quality=90)
    return file.getvalue()


def _see(client: GenAIClient) -> tuple[bool, str]:
    if client.find_ability(Ability.embed).can:
        # models for the search can't answer, they only compare
        picture = client.embed(images=[_draw_square()])[0]
        near, far = client.embed(["a red square", "a dog on a beach at night"])
        works = _compare(picture, near) > _compare(picture, far)
        return works, f"{np.size(picture)} numbers"

    # nobody guesses four digits
    number = str(random.randint(1000, 9999))
    said = client.ask(READ, [_draw_number(number)]) or ""
    return number in re.sub(r"[\s.,]", "", said), said


def _use_tools(client: GenAIClient) -> tuple[bool, str]:
    answer = client.chat_with_tools([{"role": "user", "content": WEATHER}], [TOOL])
    calls = answer.get("tool_calls") or []
    names = [str(call.get("name")) for call in calls]
    return "get_temperature" in names, answer.get("content") or ", ".join(names)


def _embed(client: GenAIClient) -> tuple[bool, str]:
    query, near, far = client.embed(
        ["a red car", "someone parks a red vehicle", "a recipe for soup"]
    )
    return _compare(query, near) > _compare(query, far), f"{np.size(query)} numbers"


def _compare(a: np.ndarray, b: np.ndarray) -> float:
    a, b = np.ravel(a), np.ravel(b)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def _hear(client: GenAIClient) -> tuple[bool, str]:
    said = client.transcribe(SPEECH.read_bytes(), "en") or ""
    words = set(re.findall(r"[a-z]+", said.lower()))
    return len(words & SPOKEN) >= 3, said
