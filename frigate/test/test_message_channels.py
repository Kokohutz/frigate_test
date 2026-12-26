"""Tests for sending messages to messengers, with a server that stands in for them."""

import json
import logging
import threading
import unittest
from collections import deque
from dataclasses import replace
from email import message_from_bytes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import requests

from frigate.config.messages import ChannelEnum, ChannelsConfig
from frigate.messages import channels as messengers
from frigate.messages.channels import (
    Message,
    NotSent,
    Trouble,
    is_nearby,
    is_ready,
    send,
)

TOKEN = "123:SECRET-token"
PICTURE = b"\xff\xd8 a picture \xff\xd9"
ADDRESS = "https://frigate.example.invalid"

MESSAGE = Message(
    title="Jemand <vor> der *Tür*",
    text="Person at Front_Door & <Garden>, 23:14",
    time=1000.5,
    camera="front",
    picture=PICTURE,
    page="/moment?camera=front&time=1000",
    facts={"rule": "Door"},
)


class StandIn:
    """Notes what it's asked, and gives the answers that a test wants."""

    def __init__(self) -> None:
        self.asked: list[dict] = []
        self.answers: deque[tuple[int, dict, bytes]] = deque()
        note, answers = self.asked.append, self.answers

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                url = urlparse(self.path)
                note(
                    {
                        "path": url.path,
                        "params": {k: v[0] for k, v in parse_qs(url.query).items()},
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": self.rfile.read(length),
                    }
                )
                status, headers, body = (
                    answers.popleft() if answers else (200, {}, b"{}")
                )
                self.send_response(status)

                for name, value in headers.items():
                    self.send_header(name, value)

                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(
            target=self.server.serve_forever, args=(0.01,), daemon=True
        )
        self.thread.start()

    def answer(self, status: int, content: dict | str = "", **headers: str) -> None:
        body = content if isinstance(content, str) else json.dumps(content)
        self.answers.append((status, headers, body.encode()))

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def read_form(request: dict) -> dict[str, bytes]:
    """Read what was sent as a form with files."""
    head = f"Content-Type: {request['headers']['content-type']}\r\n\r\n".encode()
    return {
        part.get_param("name", header="content-disposition"): part.get_payload(
            decode=True
        )
        for part in message_from_bytes(head + request["body"]).get_payload()
    }


class ChannelTest(unittest.TestCase):
    def setUp(self) -> None:
        self.server = StandIn()
        self.addCleanup(self.server.close)
        self.session = requests.Session()
        # not through a proxy of the machine that runs the tests
        self.session.trust_env = False
        self.addCleanup(self.session.close)
        patcher = patch.object(messengers, "TELEGRAM", self.server.url)
        patcher.start()
        self.addCleanup(patcher.stop)

        url = self.server.url
        self.channels = ChannelsConfig(
            telegram={"bot_token": TOKEN, "chat_id": "-42"},
            discord={"webhook_url": f"{url}/discord/SECRET"},
            slack={"webhook_url": f"{url}/slack/SECRET"},
            ntfy={"url": url, "topic": "SECRET-topic", "token": "SECRET-key"},
            webhook={"url": f"{url}/webhook?key=SECRET"},
        )

    def send(self, channel: str, message: Message = MESSAGE, address=ADDRESS) -> dict:
        send(self.session, self.channels, ChannelEnum(channel), message, address)
        return self.server.asked[-1]

    def get_error(self, channel: str, message: Message = MESSAGE) -> NotSent:
        with self.assertRaises(NotSent) as caught:
            self.send(channel, message)

        self.assertNotIn("SECRET", f"{caught.exception} {caught.exception.detail}")
        return caught.exception


class TestSending(ChannelTest):
    def test_telegram(self):
        request = self.send("telegram")
        form = read_form(request)
        self.assertEqual(request["path"], f"/bot{TOKEN}/sendPhoto")
        self.assertEqual(form["photo"], PICTURE)
        self.assertEqual(form["chat_id"], b"-42")
        self.assertEqual(
            form["caption"].decode(),
            "<b>Jemand &lt;vor&gt; der *Tür*</b>\n"
            "Person at Front_Door &amp; &lt;Garden&gt;, 23:14\n"
            '<a href="https://frigate.example.invalid/moment?camera=front&amp;time=1000">'
            "Open in Frigate</a>",
        )

    def test_telegram_without_a_picture(self):
        message = Message("Title", "x" * 9000, 1)
        request = self.send("telegram", message, address="")
        form = parse_qs(request["body"].decode())
        self.assertEqual(request["path"], f"/bot{TOKEN}/sendMessage")
        text = form["text"][0]
        self.assertTrue(text.startswith("<b>Title</b>\nxxx"))
        self.assertTrue(text.endswith("x…"))
        self.assertLessEqual(len(text.replace("<b>", "").replace("</b>", "")), 4096)

    def test_discord(self):
        request = self.send("discord")
        form = read_form(request)
        content = json.loads(form["payload_json"])
        self.assertEqual(form["files[0]"], PICTURE)
        self.assertEqual(
            content["content"],
            "**Jemand <vor\\> der \\*Tür\\***\n"
            "Person at Front\\_Door & <Garden\\>, 23:14\n"
            "[Open in Frigate](<https://frigate.example.invalid/moment?camera=front&time=1000>)",
        )
        # nobody can be called by a name like @everyone
        self.assertEqual(content["allowed_mentions"], {"parse": []})

        request = self.send("discord", Message("Title", "x" * 9000, 1))
        self.assertEqual(len(json.loads(request["body"])["content"]), 2000)

    def test_slack(self):
        request = self.send("slack")
        self.assertEqual(
            json.loads(request["body"])["text"],
            "*Jemand &lt;vor&gt; der *Tür**\n"
            "Person at Front_Door &amp; &lt;Garden&gt;, 23:14\n"
            "<https://frigate.example.invalid/moment?camera=front&amp;time=1000|Open in Frigate>",
        )

    def test_ntfy(self):
        request = self.send("ntfy")
        self.assertEqual(request["path"], "/SECRET-topic")
        self.assertEqual(request["body"], PICTURE)
        self.assertEqual(request["headers"]["authorization"], "Bearer SECRET-key")
        self.assertEqual(
            request["params"],
            {
                "title": MESSAGE.title,
                "message": MESSAGE.text,
                "click": f"{ADDRESS}{MESSAGE.page}",
                "filename": "picture.jpg",
            },
        )

        # The text is the content if there's no picture, so it can be longer
        long = Message("Title", "ü" * 9000, 1)
        request = self.send("ntfy", long, address="")
        self.assertEqual(request["params"], {"title": "Title"})
        self.assertEqual(request["body"].decode(), "ü" * 2000)

        request = self.send("ntfy", replace(long, picture=PICTURE), address="")
        self.assertEqual(request["params"]["message"], "ü" * 500)
        self.assertEqual(request["body"], PICTURE)

    def test_webhook(self):
        request = self.send("webhook")
        self.assertEqual(request["params"], {"key": "SECRET"})
        content = json.loads(request["body"])
        self.assertTrue(content.pop("picture").startswith("data:image/jpeg;base64,/9"))
        self.assertEqual(
            content,
            {
                "source": "frigate",
                "kind": "rule",
                "title": MESSAGE.title,
                "message": MESSAGE.text,
                "camera": "front",
                "time": 1000.5,
                "url": f"{ADDRESS}{MESSAGE.page}",
                "rule": "Door",
            },
        )


class TestTrouble(ChannelTest):
    def test_not_set_up(self):
        channels = ChannelsConfig(telegram={"bot_token": TOKEN})

        for channel in ChannelEnum:
            with self.subTest(channel):
                self.assertTrue(is_ready(self.channels, channel))

                if channel != ChannelEnum.push:
                    self.assertFalse(is_ready(channels, channel))

        self.channels = channels
        self.assertEqual(self.get_error("telegram").trouble, Trouble.missing)
        self.assertEqual(self.server.asked, [])

    def test_refused(self):
        self.server.answer(401, {"ok": False, "description": "Unauthorized"})
        self.server.answer(401, {"ok": False, "description": "Unauthorized"})
        error = self.get_error("telegram")
        self.assertEqual(error.trouble, Trouble.refused)
        self.assertEqual(error.detail, "401: Unauthorized")
        # it can't work until somebody changes something
        self.assertIsNone(error.retry_after)

    def test_without_the_picture_if_need_be(self):
        """The server of ntfy only takes files if somebody has allowed that."""
        self.server.answer(400, {"code": 40014, "error": "attachments not allowed"})
        request = self.send("ntfy")
        self.assertEqual(len(self.server.asked), 2)
        self.assertEqual(request["body"].decode(), MESSAGE.text)
        self.assertNotIn("filename", request["params"])
        self.assertEqual(request["params"]["title"], MESSAGE.title)

    def test_never_shows_secrets(self):
        for answer in (
            f"no webhook at {self.server.url}/discord/SECRET?wait=1",
            {"message": f"{self.server.url}/discord/SECRET is unknown"},
            "<html>SECRET</html>",
        ):
            with self.subTest(answer):
                self.server.answer(404, answer)
                error = self.get_error("discord", Message("Title", "Text", 1))
                self.assertTrue(error.detail.startswith("404: "))
                self.assertLess(len(error.detail), 220)

    def test_never_logs_secrets(self):
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger("frigate").debug("at least one line")

            for channel in ("telegram", "discord", "slack", "ntfy", "webhook"):
                self.send(channel)

            self.channels.webhook.url = "http://127.0.0.1:1/SECRET"
            self.get_error("webhook")
            # others can still be followed
            self.session.get(f"{self.server.url}/other")

        text = "\n".join(logs.output)
        self.assertNotIn("SECRET", text)
        self.assertIn("/other", text)

    def test_too_many(self):
        for answer, headers, wait in (
            ({"parameters": {"retry_after": 17}}, {}, 17),
            ({"message": "slow down", "retry_after": 0.3}, {}, 1),
            ("rate limited", {"retry-after": "120"}, 120),
            ("rate limited", {"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"}, 30),
            ({"parameters": None, "retry_after": 1e9}, {}, 3600),
        ):
            with self.subTest(answer):
                self.server.answer(429, answer, **headers)
                error = self.get_error("slack")
                self.assertEqual(error.trouble, Trouble.busy)
                self.assertEqual(error.retry_after, wait)

    def test_broken(self):
        self.server.answer(502, "<html>Bad gateway</html>")
        error = self.get_error("telegram")
        self.assertEqual(error.trouble, Trouble.broken)
        self.assertEqual(error.detail, "502: Bad Gateway")
        self.assertIsNotNone(error.retry_after)

    def test_unreachable(self):
        self.channels.webhook.url = "http://127.0.0.1:1/SECRET"
        error = self.get_error("webhook")
        self.assertEqual(error.trouble, Trouble.unreachable)
        self.assertIsNotNone(error.retry_after)

    def test_wrong_address(self):
        for address in ("SECRET", "ftp://host/SECRET", "http://[SECRET", "http://"):
            with self.subTest(address):
                self.channels.webhook.url = address
                error = self.get_error("webhook")
                self.assertEqual(error.trouble, Trouble.address)
                self.assertIsNone(error.retry_after)

    def test_only_goes_where_it_should(self):
        self.server.answer(307, "", location=f"{self.server.url}/elsewhere")
        error = self.get_error("webhook", Message("Title", "Text", 1))
        self.assertEqual(error.trouble, Trouble.refused)
        self.assertEqual(error.detail, "307: Temporary Redirect")
        self.assertEqual(len(self.server.asked), 1)

    def test_a_group_with_a_new_number(self):
        """Telegram gives a group another number when it grows."""
        self.server.answer(
            400,
            {
                "ok": False,
                "description": "Bad Request: group chat was upgraded to a supergroup chat",
                "parameters": {"migrate_to_chat_id": -100777},
            },
        )
        request = self.send("telegram")
        form = read_form(request)
        self.assertEqual(form["chat_id"], b"-100777")
        self.assertEqual(form["photo"], PICTURE)


class TestNearby(unittest.TestCase):
    def ask(self, url: str, *addresses: str) -> bool:
        found = [(None, None, None, "", (address, 0)) for address in addresses]

        with patch("socket.getaddrinfo", return_value=found) as look_up:
            is_near = is_nearby(url)

        self.host = look_up.call_args.args[0]
        return is_near

    def test_the_own_network(self):
        self.assertTrue(self.ask("http://nas.local:8080/x", "192.168.1.5"))
        self.assertEqual(self.host, "nas.local")
        self.assertTrue(self.ask("http://nas", "10.0.0.1", "fd00::1", "fe80::1%eth0"))
        self.assertTrue(self.ask("http://localhost", "127.0.0.1", "::1"))

    def test_anywhere_else(self):
        self.assertFalse(self.ask("https://ntfy.sh", "159.203.148.75"))
        # it may take either of them
        self.assertFalse(self.ask("https://x.example", "10.0.0.1", "2606:4700::1111"))

    def test_nobody_knows(self):
        with (
            patch("socket.getaddrinfo", side_effect=OSError),
            self.assertRaises(NotSent) as caught,
        ):
            is_nearby("http://nas.local")

        # it's worth another try, for example after a power cut
        self.assertEqual(caught.exception.trouble, Trouble.unreachable)
        self.assertIsNotNone(caught.exception.retry_after)

        with self.assertRaises(NotSent) as caught:
            is_nearby("http://[SECRET")

        self.assertEqual(caught.exception.trouble, Trouble.address)
        self.assertIsNone(caught.exception.retry_after)


if __name__ == "__main__":
    unittest.main()
