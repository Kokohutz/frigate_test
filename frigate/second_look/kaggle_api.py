"""Talks to Kaggle, as far as a second look needs it.

That's the protocol of Kaggle's own command line program, which would bring along dozens
of other packages: https://github.com/Kaggle/kaggle-cli
"""

import json
import logging
import re
import time
from collections.abc import Callable
from datetime import datetime
from enum import StrEnum
from functools import cached_property
from typing import Any, NamedTuple, TypeVar
from urllib.parse import urlsplit

import requests
from requests.auth import AuthBase, HTTPBasicAuth

logger = logging.getLogger(__name__)

Answer = TypeVar("Answer")

API_URL = "https://api.kaggle.com/v1"
SITE_URL = "https://www.kaggle.com"
# what Kaggle's addresses for files have to start with
FILE_SCHEME = "https"

KERNELS = "kernels.KernelsApiService"
DATASETS = "datasets.DatasetApiService"

# seconds to connect, and to wait for more
TIMEOUT = (10, 60)
FILE_TIMEOUT = (10, 300)
# enough for a router that connects anew, which takes two minutes
MAX_ATTEMPTS = 7
FIRST_PAUSE = 2.0
# Kaggle may ask for a longer one
MAX_PAUSE = 600.0

# results are much smaller
MAX_FILE_SIZE = 256 * 1024 * 1024
# messages from Kaggle are shown to users
MAX_MESSAGE_LENGTH = 300


class Problem(StrEnum):
    """What can go wrong, each with another way out."""

    # the login isn't valid, or not anymore
    LOGIN = "login"
    # Kaggle can't be reached
    OFFLINE = "offline"
    # there's no GPU time left this week
    QUOTA = "quota"
    # an account needs a verified phone number for GPUs and the internet
    UNVERIFIED = "unverified"
    # Kaggle doesn't want to, for the reason that it has given
    REFUSED = "refused"
    # the script didn't get to its end
    FAILED = "failed"
    # what was found doesn't fit to what's known for certain
    UNFIT = "unfit"
    # nothing was heard of it for too long
    LATE = "late"


class KaggleError(Exception):
    """Something at Kaggle didn't work."""

    def __init__(self, problem: Problem, message: str = "") -> None:
        """Remember what went wrong.

        Args:
            problem: The kind of problem
            message: What Kaggle has to say about it
        """
        super().__init__(f"{problem}: {message}" if message else str(problem))
        self.problem = problem
        self.message = message[:MAX_MESSAGE_LENGTH]


class Quota(NamedTuple):
    """How many hours an account may use GPUs."""

    left: float
    total: float
    # when the next week starts
    renewed_at: float | None


class ScriptState(StrEnum):
    """What a script is doing."""

    WAITING = "waiting"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    # it was only just started, or somebody has deleted it
    MISSING = "missing"


class _Bearer(AuthBase):
    """Logs in with a token."""

    def __init__(self, token: str) -> None:
        self.token = token

    def __call__(self, request: requests.PreparedRequest) -> requests.PreparedRequest:
        request.headers["Authorization"] = f"Bearer {self.token}"
        return request


# Kaggle names states like KERNEL_WORKER_STATUS_RUNNING, RUNNING or running
_SCRIPT_STATES = {
    "queued": ScriptState.WAITING,
    "newscript": ScriptState.WAITING,
    "running": ScriptState.RUNNING,
    "complete": ScriptState.DONE,
    "error": ScriptState.FAILED,
    "cancelrequested": ScriptState.FAILED,
    "cancelacknowledged": ScriptState.FAILED,
}


class Kaggle:
    """Somebody's account at Kaggle."""

    def __init__(
        self,
        login: str,
        sleep: Callable[[float], object] = time.sleep,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        """Get ready to log in.

        Args:
            login: An API token, "user:key", or the content of a kaggle.json file
            sleep: How to pause before another attempt. It may raise an exception to
                give up
            max_attempts: How often to try what may work the next time
        """
        self._login = login
        self._sleep = sleep
        self._max_attempts = max_attempts

    @cached_property
    def user(self) -> str:
        """Whose account it is."""
        if isinstance(self._auth, HTTPBasicAuth):
            return str(self._auth.username)

        answer = self._call(
            "security.OAuthService", "IntrospectToken", token=self._auth.token
        )

        if not answer.get("active") or not answer.get("username"):
            raise KaggleError(Problem.LOGIN)

        return str(answer["username"])

    @cached_property
    def _auth(self) -> "HTTPBasicAuth | _Bearer":
        return _read_login(self._login)

    def get_quota(self) -> Quota | None:
        """Ask how long the account may use GPUs this week, None if nobody knows."""
        try:
            answer = self._call(KERNELS, "GetAcceleratorQuotaStatistics")
            gpu = answer["gpuQuota"]
            total, used, reserved = (
                float(gpu.get(name, "0s").rstrip("s")) / 3600
                for name in ("totalTimeAllowed", "timeUsed", "timeReserved")
            )
        except _NotFound as e:
            if e.problem == Problem.LOGIN:
                raise

            return None
        except (AttributeError, KeyError, TypeError, ValueError):
            return None

        try:
            renewed_at = datetime.fromisoformat(answer["quotaRefreshTime"]).timestamp()
        except (KeyError, TypeError, ValueError):
            renewed_at = None

        return Quota(max(0.0, total - used - reserved), total, renewed_at)

    def upload(self, name: str, data: bytes) -> str:
        """Upload a file.

        Args:
            name: What it's called
            data: Its content

        Returns:
            How to refer to it in a dataset
        """

        def send() -> str:
            place = self._post(
                "blobs.BlobApiService",
                "StartBlobUpload",
                {
                    "type": "DATASET",
                    "name": name,
                    "contentLength": len(data),
                    "lastModifiedEpochSeconds": int(time.time()),
                },
            )
            # it isn't Kaggle itself that keeps the files, so it mustn't see the login
            response = requests.put(
                _check_address(place["createUrl"]), data=data, timeout=FILE_TIMEOUT
            )
            response.raise_for_status()
            return str(place["token"])

        return self._persist(send)

    def create_dataset(self, name: str, title: str, files: list[str]) -> str:
        """Make a private dataset out of uploaded files.

        Args:
            name: How it's called in its address
            title: How it's called elsewhere
            files: What upload() has returned for each file

        Returns:
            The full name of the dataset
        """
        answer = self._call(
            DATASETS,
            "CreateDataset",
            ownerSlug=self.user,
            slug=name,
            title=title,
            licenseName="unknown",
            isPrivate=True,
            files=[{"token": token} for token in files],
        )

        if answer.get("error") or str(answer.get("status", "ok")).lower() != "ok":
            raise _refusal(answer.get("error") or answer["status"])

        return f"{self.user}/{name}"

    def is_dataset_ready(self, dataset: str) -> bool:
        """Whether scripts can use a dataset by now."""
        user, _, name = dataset.partition("/")

        try:
            answer = self._call(
                DATASETS, "GetDatasetStatus", ownerSlug=user, datasetSlug=name
            )
        except _NotFound:
            # it was only just made
            return False

        status = _simplify(answer.get("status"))

        if status.endswith(("failed", "deleted")):
            raise KaggleError(Problem.REFUSED, "Kaggle couldn't process the pictures")

        return status.endswith("ready")

    def delete_dataset(self, dataset: str) -> None:
        """Delete a dataset with all of its files. It's fine if it's gone already."""
        user, _, name = dataset.partition("/")
        self._delete(DATASETS, "DeleteDataset", ownerSlug=user, datasetSlug=name)

    def run_script(
        self, name: str, title: str, code: str, dataset: str, max_time: float
    ) -> str:
        """Start a private Python script on a machine with GPUs.

        Args:
            name: How it's called in its address, which has to fit to the title
            title: How it's called elsewhere
            code: The script
            dataset: What it works on
            max_time: After how many seconds it gets stopped

        Returns:
            The full name of the script
        """
        # after a second attempt, it would run twice
        answer = self._call(
            KERNELS,
            "SaveKernel",
            max_attempts=1,
            slug=f"{self.user}/{name}",
            newTitle=title,
            text=code,
            language="python",
            kernelType="script",
            isPrivate=True,
            enableGpu=True,
            machineShape="NvidiaTeslaT4",
            # it downloads the model
            enableInternet=True,
            datasetDataSources=[dataset],
            sessionTimeoutSeconds=int(max_time),
        )

        if answer.get("error"):
            raise _refusal(answer["error"])

        # with a title that's taken, Kaggle chooses another name
        script = urlsplit(str(answer.get("ref") or answer.get("url") or "")).path
        script = script.strip("/").removeprefix("code/").removeprefix("kernels/")

        if answer.get("invalidDatasetSources"):
            if script:
                self.delete_script(script)

            raise KaggleError(Problem.REFUSED, "The script can't use the pictures")

        return script if script.count("/") == 1 else f"{self.user}/{name}"

    def get_script_state(self, script: str) -> tuple[ScriptState, str]:
        """Ask what a script is doing.

        Args:
            script: Its full name

        Returns:
            What it's doing, and why it has failed
        """
        user, _, name = script.partition("/")

        try:
            answer = self._call(
                KERNELS, "GetKernelSessionStatus", userName=user, kernelSlug=name
            )
        except _NotFound as e:
            return ScriptState.MISSING, e.message

        status = _simplify(answer.get("status")) or "queued"

        for ending, state in _SCRIPT_STATES.items():
            if status.endswith(ending):
                return state, str(answer.get("failureMessage") or "")

        raise KaggleError(Problem.REFUSED, f"Unknown state: {status}")

    def get_output(self, script: str, file_name: str) -> tuple[bytes | None, str]:
        """Get what a script has written.

        Args:
            script: Its full name
            file_name: The file to get

        Returns:
            The content of the file, None if there isn't one, and what was printed
        """
        user, _, name = script.partition("/")
        body: dict[str, Any] = {"userName": user, "kernelSlug": name, "pageSize": 100}
        printed = ""

        while True:
            answer = self._call(KERNELS, "ListKernelSessionOutput", **body)
            printed = printed or _read_log(answer.get("log"))

            for file in answer.get("files") or []:
                if file.get("fileName") == file_name:
                    return self._persist(lambda: _download(file["url"])), printed

            if not answer.get("nextPageToken"):
                return None, printed

            body["pageToken"] = answer["nextPageToken"]

    def delete_script(self, script: str) -> None:
        """Stop and delete a script. It's fine if it's gone already."""
        user, _, name = script.partition("/")
        self._delete(KERNELS, "DeleteKernel", userName=user, kernelSlug=name)

    def _delete(self, service: str, method: str, **body: Any) -> None:
        try:
            answer = self._call(service, method, **body)
        except _NotFound:
            return

        if answer.get("error"):
            raise _refusal(answer["error"])

    def _call(
        self, service: str, method: str, max_attempts: int | None = None, **body: Any
    ) -> dict[str, Any]:
        """Ask Kaggle for something, and again if it's only a hiccup."""
        return self._persist(lambda: self._post(service, method, body), max_attempts)

    def _post(self, service: str, method: str, body: dict[str, Any]) -> dict[str, Any]:
        response = requests.post(
            f"{API_URL}/{service}/{method}",
            json=body,
            auth=self._auth,
            timeout=TIMEOUT,
            allow_redirects=False,
        )

        try:
            answer = response.json()
        except ValueError:
            answer = {}

        if not isinstance(answer, dict):
            answer = {}

        # some errors come with a status that says otherwise
        code = answer.get("code")
        status = code if isinstance(code, int) else response.status_code

        if status == 429 or status >= 500:
            response.status_code = status
            response.raise_for_status()

        if status < 300:
            return answer

        if status == 401:
            raise KaggleError(Problem.LOGIN)

        refusal = _refusal(answer.get("message") or f"Error {status}")

        if status == 403:
            # for things that don't exist, Kaggle says that access to them is denied
            is_known = refusal.problem != Problem.REFUSED
            problem = refusal.problem if is_known else Problem.LOGIN
            raise _NotFound(problem, refusal.message)

        if status == 404:
            raise _NotFound(refusal.problem, refusal.message)

        raise refusal

    def _persist(
        self, attempt: Callable[[], Answer], max_attempts: int | None = None
    ) -> Answer:
        """Try something again as long as it may work the next time."""
        attempts = max_attempts or self._max_attempts
        pause = FIRST_PAUSE
        wanted_pause = 0.0

        while True:
            attempts -= 1

            try:
                return attempt()
            except requests.RequestException as e:
                # the message of the exception could tell the signed address of a file
                reason = _describe(e)
                logger.debug("Kaggle: %s, %s attempts left", reason, attempts)

                if attempts <= 0:
                    raise KaggleError(Problem.OFFLINE, reason) from None

                wanted_pause = _read_pause(e)

            self._sleep(min(max(pause, wanted_pause), MAX_PAUSE))
            pause *= 2


class _NotFound(KaggleError):
    """Something doesn't exist, or the account may not know that it does."""


def _read_login(login: str) -> HTTPBasicAuth | _Bearer:
    """Understand a login in any of the ways in which Kaggle hands it out."""
    login = login.strip()

    if login.startswith("{"):
        try:
            file = json.loads(login)
            login = f"{file['username']}:{file['key']}"
        except (KeyError, TypeError, ValueError):
            raise KaggleError(Problem.LOGIN) from None

    # anything else can't be sent as a header
    if not re.fullmatch(r"[\x21-\x7e]+", login):
        raise KaggleError(Problem.LOGIN)

    user, colon, key = login.partition(":")
    return HTTPBasicAuth(user, key) if colon else _Bearer(login)


def _refusal(message: object) -> KaggleError:
    """Find out from what Kaggle says why it doesn't want to."""
    text = str(message)
    words = text.lower()

    if "quota" in words:
        return KaggleError(Problem.QUOTA, text)

    if "phone" in words or "verif" in words:
        return KaggleError(Problem.UNVERIFIED, text)

    return KaggleError(Problem.REFUSED, text)


def _simplify(name: object) -> str:
    return re.sub(r"[^a-z]", "", str(name or "").lower())


def _describe(error: requests.RequestException) -> str:
    """Say what went wrong without addresses, which may be secret."""
    if error.response is not None:
        return f"Error {error.response.status_code}"

    if isinstance(error, requests.Timeout):
        return "No answer"

    return "No connection"


def _read_pause(error: requests.RequestException) -> float:
    """Find out how many seconds to wait before another attempt."""
    if error.response is None:
        return 0

    try:
        return float(error.response.headers.get("Retry-After", 0))
    except ValueError:
        return 0


def _check_address(address: object) -> str:
    """Only use addresses for files that nobody else can listen in to."""
    if urlsplit(str(address)).scheme != FILE_SCHEME:
        raise KaggleError(Problem.REFUSED, "Not a safe address for files")

    return str(address)


def _download(address: object) -> bytes:
    with requests.get(
        _check_address(address), stream=True, timeout=FILE_TIMEOUT
    ) as response:
        response.raise_for_status()
        content = bytearray()

        for chunk in response.iter_content(1024 * 1024):
            content += chunk

            if len(content) > MAX_FILE_SIZE:
                raise KaggleError(Problem.REFUSED, "The results are too large")

    return bytes(content)


def _read_log(log: object) -> str:
    """Get what was printed out of Kaggle's log, which notes when for each line."""
    text = str(log or "")

    try:
        return "".join(str(entry["data"]) for entry in json.loads(text))
    except (KeyError, TypeError, ValueError):
        return text
