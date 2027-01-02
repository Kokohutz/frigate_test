"""Talks to the programs that run at Modal, see program.py and sounds.py."""

from collections.abc import Iterable
from typing import Annotated, Any, TypeVar
from urllib.parse import quote

import requests
from pydantic import BaseModel, Field, ValidationError

from frigate.parcels.answers import Places
from frigate.people.answers import DescriptionBody
from frigate.pictures.answers import Numbers
from frigate.plates.answers import PlateBody
from frigate.sounds.answers import HeardBody

# the program answers this quickly, once it runs
READY_TIMEOUT = 10.0
# Modal answers with this while there's no machine for the program
STATUS_ASLEEP = 503
CONNECTIONS = 8

Share = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
# the number of the label, the score, and the box as left, top, right and bottom
Found = tuple[int, Share, Share, Share, Share, Share]


Answer = TypeVar("Answer", bound=BaseModel)


class NotReady(Exception):
    """The machine isn't awake."""


class Refused(Exception):
    """The program, or Modal in its place, doesn't do what it should."""

    def __init__(self, message: str, is_login: bool = False) -> None:
        """Note what's wrong.

        Args:
            message: What there is to say about it
            is_login: Whether the key isn't accepted
        """
        super().__init__(message)
        self.is_login = is_login


class PictureAnswer(BaseModel):
    """What was found in a picture, and how many milliseconds that took."""

    # None if the model isn't ready yet
    found: list[Found] | None
    took: Annotated[float, Field(ge=0, allow_inf_nan=False)]


class PackageAnswer(BaseModel):
    """What was found in each look at each picture, None if it can't be decoded."""

    found: list[list[list[Found]] | None]


class PeopleAnswer(BaseModel):
    """What somebody looks like in each picture, None if it can't be decoded."""

    found: list[DescriptionBody | None]


class PlateAnswer(BaseModel):
    """What can be read on a license plate, None if nothing can be decoded."""

    found: PlateBody | None


class PlacesAnswer(BaseModel):
    """What has changed since somebody was there, None if it can't be decoded."""

    found: Places | None


class MeaningsAnswer(BaseModel):
    """What each picture shows, None if it can't be opened."""

    found: list[Numbers | None]


class SoundsAnswer(BaseModel):
    """What can be heard in each recording, None if it can't be decoded."""

    found: list[HeardBody | None]


class VideoAnswer(BaseModel):
    """How far a smooth video is."""

    # from 0 to 1, until it's ready
    progress: Share | None = None
    # how many pictures there are in the end
    pictures: int | None = None
    # why there won't be one
    problem: str | None = None


class Server:
    """One of the programs in one account."""

    def __init__(self, url: str, key_id: str, key_secret: str) -> None:
        """Get ready without connecting.

        Args:
            url: Where the program is
            key_id: The key that Modal wants to see
            key_secret: Its secret part
        """
        self.url = url
        # keeps connections open, as it takes a while to make one
        self.session = requests.Session()
        self.session.mount(
            "https://", requests.adapters.HTTPAdapter(pool_maxsize=CONNECTIONS)
        )
        self.session.headers.update(
            {
                "Modal-Key": key_id,
                "Modal-Secret": key_secret,
                "User-Agent": "frigate",
            }
        )

    def get_ready(self) -> str:
        """Wake the machine up, if it sleeps.

        Returns:
            What kind of GPU it has, if any

        Raises:
            NotReady: It's still waking up
        """
        try:
            answer = self._request("GET", "/ready", READY_TIMEOUT)
        except requests.ReadTimeout as e:
            raise NotReady("It takes too long to answer") from e

        gpu = answer.get("gpu") if isinstance(answer, dict) else None

        if not isinstance(gpu, str):
            raise Refused("Something else than the program has answered")

        return gpu

    def look_at_picture(
        self,
        picture: bytes,
        min_score: float,
        timeout: float,
        library: str | None = None,
    ) -> PictureAnswer:
        """Let it find the objects in a JPEG.

        Args:
            picture: The JPEG
            min_score: The lowest score to report
            timeout: How many seconds it may take
            library: Which model from the library has to look, instead of the large one
        """
        path = f"/picture?min_score={min_score:.4f}"

        if library is not None:
            path += f"&model={quote(library, safe='')}"

        return self._look(PictureAnswer, path, picture, timeout)

    def look_at_package(self, package: bytes, timeout: float) -> PackageAnswer:
        """Let it find the objects in pictures from recordings.

        Args:
            package: A packed Package
            timeout: How many seconds it may take
        """
        return self._look(PackageAnswer, "/package", package, timeout)

    def look_at_somebody(
        self, portraits: bytes, label: int, timeout: float
    ) -> PeopleAnswer:
        """Let it describe what somebody looks like.

        Args:
            portraits: Packed Portraits
            label: Which number people have in what it finds
            timeout: How many seconds it may take
        """
        return self._look(PeopleAnswer, f"/people?label={label}", portraits, timeout)

    def look_at_vehicle(
        self, runs: bytes, labels: Iterable[int], timeout: float
    ) -> PlateAnswer:
        """Let it read the license plate of a vehicle.

        Args:
            runs: Packed Runs
            labels: Which numbers vehicles have in what it finds
            timeout: How many seconds it may take
        """
        query = "&".join(f"label={label}" for label in labels)
        return self._look(PlateAnswer, f"/plate?{query}", runs, timeout)

    def compare(self, comparison: bytes, timeout: float) -> PlacesAnswer:
        """Let it find out whether somebody has left or taken a package.

        Args:
            comparison: A packed Comparison
            timeout: How many seconds it may take
        """
        return self._look(PlacesAnswer, "/changes", comparison, timeout)

    def describe_pictures(self, pictures: bytes, timeout: float) -> MeaningsAnswer:
        """Let it tell what pictures show.

        Args:
            pictures: Packed Pictures
            timeout: How many seconds it may take
        """
        return self._look(MeaningsAnswer, "/pictures", pictures, timeout)

    def listen(self, package: bytes, timeout: float) -> SoundsAnswer:
        """Let it find out what can be heard in recordings.

        Args:
            package: The packed sound of them
            timeout: How many seconds it may take
        """
        return self._look(SoundsAnswer, "/sounds", package, timeout)

    def start_video(self, video: bytes, timeout: float) -> str:
        """Let it make a smooth copy of a video.

        Returns:
            An id to ask with
        """
        answer = self._request("POST", "/smooth", timeout, video)
        id = answer.get("id") if isinstance(answer, dict) else None

        if not isinstance(id, str) or not id.isalnum():
            raise Refused("The results are damaged")

        return id

    def ask_about_video(self, id: str) -> VideoAnswer:
        """Ask how far a copy is, which also keeps the GPU awake."""
        answer = self._request("GET", f"/smooth?id={id}", READY_TIMEOUT)

        try:
            return VideoAnswer.model_validate(answer)
        except ValidationError as e:
            raise Refused("The results are damaged") from e

    def fetch_video(self, id: str, timeout: float) -> bytes:
        """Get the copy, once it's ready."""
        return self._send("GET", f"/smooth/video?id={id}", timeout).content

    def _look(
        self, kind: type[Answer], path: str, body: bytes, timeout: float
    ) -> Answer:
        answer = self._request("POST", path, timeout, body)

        try:
            return kind.model_validate(answer)
        except ValidationError as e:
            raise Refused("The results are damaged") from e

    def _request(
        self, method: str, path: str, timeout: float, body: bytes | None = None
    ) -> Any:
        try:
            return self._send(method, path, timeout, body).json()
        except requests.JSONDecodeError as e:
            raise Refused("Something else than the program has answered") from e

    def _send(
        self, method: str, path: str, timeout: float, body: bytes | None = None
    ) -> requests.Response:
        def send() -> requests.Response:
            return self.session.request(
                method,
                self.url + path,
                data=body,
                headers={"Content-Type": "application/octet-stream"} if body else None,
                timeout=timeout,
                allow_redirects=False,
            )

        try:
            response = send()
        except requests.Timeout:
            raise
        except requests.ConnectionError:
            # the connection may have been closed after a while without any use
            response = send()

        if response.status_code == STATUS_ASLEEP:
            raise NotReady("There's no machine for it")

        if response.status_code != requests.codes.ok:
            raise Refused(
                f"Modal has answered with status {response.status_code}",
                response.status_code in (401, 403),
            )

        return response
