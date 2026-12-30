"""A pretend camera that turns, zooms and has a speaker, for tests."""

import base64
import hashlib
import http.server
import re
import socket
import socketserver
import struct
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import IO

_SPACES = "http://www.onvif.org/ver10/tptz"
_NAMES = {
    "s": "http://www.w3.org/2003/05/soap-envelope",
    "tt": "http://www.onvif.org/ver10/schema",
    "tds": "http://www.onvif.org/ver10/device/wsdl",
    "trt": "http://www.onvif.org/ver10/media/wsdl",
    "tptz": "http://www.onvif.org/ver20/ptz/wsdl",
    "timg": "http://www.onvif.org/ver20/imaging/wsdl",
}
_SERVICES = ("tds", "trt", "tptz", "timg")


class RemoteCamera:
    """Answers over ONVIF and RTSP, and remembers what it was told to do."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        *,
        user: str = "admin",
        password: str = "pass word",
        turns: bool = True,
        zooms: bool = True,
        focuses: bool = False,
        speaker: bool = True,
        microphone: bool = True,
        presets: tuple[str, ...] = ("Gate", "Garden"),
        wants_plain_password: bool = False,
        clock_error: float = 0.0,
        app_password: str | None = None,
        ports: tuple[int, int, int] = (0, 0, 0),
    ) -> None:
        self.user = user
        self.password = password
        self.turns = turns
        self.zooms = zooms
        self.focuses = focuses
        self.speaker = speaker
        self.microphone = microphone
        self.presets = presets
        self.wants_plain_password = wants_plain_password
        self.clock_error = clock_error
        # with it, only the maker's app can talk, on a port of its own
        self.app_password = app_password
        # what it was told to do, and the login attempts that failed
        self.moves: list[str] = []
        self.refused = 0
        self.app_refused = 0
        # bytes of sound that arrived for the speaker
        self.heard = 0
        camera = self

        class Onvif(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                status, answer = camera._answer(body)
                self.send_response(status)
                self.send_header("Content-Type", "application/soap+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(answer.encode())))
                self.end_headers()
                self.wfile.write(answer.encode())

            def log_message(self, *_: object) -> None:
                pass

        class Rtsp(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                try:
                    camera._talk(self.request)
                except OSError:
                    pass

        class App(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                try:
                    camera._talk_to_app(self.rfile, self.wfile)
                except OSError:
                    pass

        class TcpServer(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.servers: list[socketserver.BaseServer] = [
            http.server.ThreadingHTTPServer((host, ports[0]), Onvif),
            TcpServer((host, ports[1]), Rtsp),
        ]

        if app_password is not None:
            self.servers.append(TcpServer((host, ports[2]), App))

        self.host = host
        self.onvif_port, self.rtsp_port, *others = (
            s.server_address[1] for s in self.servers
        )
        self.app_port = others[0] if others else None

        for server in self.servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        for server in self.servers:
            server.shutdown()
            server.server_close()

    # ---- ONVIF

    def _answer(self, body: str) -> tuple[int, str]:
        inside = re.search(r"<(?:[\w-]+:)?Body>\s*<(?:[\w-]+:)?(\w+)", body)
        question = inside[1] if inside else ""

        if question == "GetSystemDateAndTime":
            return 200, _wrap(self._time())

        if not self._knows(body):
            self.refused += 1
            return 400, _wrap(
                "<s:Fault><s:Code><s:Value>s:Sender</s:Value></s:Code><s:Reason>"
                '<s:Text xml:lang="en">Not authorized</s:Text></s:Reason></s:Fault>'
            )

        answers: dict[str, Callable[[], str]] = {
            "GetServices": self._services,
            "GetCapabilities": self._capabilities,
            "GetDeviceInformation": lambda: (
                "<tds:GetDeviceInformationResponse><tds:Manufacturer>Tapo"
                "</tds:Manufacturer><tds:Model>C225</tds:Model><tds:FirmwareVersion>1"
                "</tds:FirmwareVersion><tds:SerialNumber>1</tds:SerialNumber>"
                "<tds:HardwareId>1</tds:HardwareId></tds:GetDeviceInformationResponse>"
            ),
            "GetProfiles": self._profiles,
            "GetVideoSources": lambda: (
                '<trt:GetVideoSourcesResponse><trt:VideoSources token="v">'
                "<tt:Framerate>15</tt:Framerate><tt:Resolution><tt:Width>1920"
                "</tt:Width><tt:Height>1080</tt:Height></tt:Resolution>"
                "</trt:VideoSources></trt:GetVideoSourcesResponse>"
            ),
            "GetAudioSources": lambda: (
                '<trt:GetAudioSourcesResponse><trt:AudioSources token="a">'
                "<tt:Channels>1</tt:Channels></trt:AudioSources>"
                "</trt:GetAudioSourcesResponse>"
            ),
            "GetAudioOutputs": lambda: (
                "<trt:GetAudioOutputsResponse>"
                + ('<trt:AudioOutputs token="o"/>' if self.speaker else "")
                + "</trt:GetAudioOutputsResponse>"
            ),
            "GetImagingSettings": lambda: (
                "<timg:GetImagingSettingsResponse><timg:ImagingSettings>"
                + (
                    "<tt:Focus><tt:AutoFocusMode>AUTO</tt:AutoFocusMode></tt:Focus>"
                    if self.focuses
                    else ""
                )
                + "</timg:ImagingSettings></timg:GetImagingSettingsResponse>"
            ),
            "GetNodes": self._nodes,
            "GetPresets": lambda: (
                "<tptz:GetPresetsResponse>"
                + "".join(
                    f'<tptz:Preset token="{i}"><tt:Name>{name}</tt:Name></tptz:Preset>'
                    for i, name in enumerate(self.presets, 1)
                )
                + "</tptz:GetPresetsResponse>"
            ),
        }

        if question in answers:
            return 200, _wrap(answers[question]())

        if question in ("ContinuousMove", "Stop", "GotoPreset"):
            speeds = re.findall(r'(?:[xy])="(-?[\d.]+)"', body)
            token = re.search(r"PresetToken>(\w+)<", body)
            told = " ".join([question, *speeds, *([token[1]] if token else [])])
            self.moves.append(told)
            return 200, _wrap(f"<tptz:{question}Response/>")

        return 500, _wrap(
            "<s:Fault><s:Code><s:Value>s:Receiver</s:Value></s:Code><s:Reason>"
            '<s:Text xml:lang="en">Not supported</s:Text></s:Reason></s:Fault>'
        )

    def _knows(self, body: str) -> bool:
        def get(name: str) -> str:
            found = re.search(rf"<(?:[\w-]+:)?{name}(?:\s[^>]*)?>([^<]*)<", body)
            return found[1] if found else ""

        if get("Username") != self.user:
            return False

        is_plain = "#PasswordText" in body

        if self.wants_plain_password or is_plain:
            return self.wants_plain_password and get("Password") == self.password

        created = datetime.fromisoformat(get("Created").replace("Z", "+00:00"))
        now = datetime.now(UTC) + timedelta(seconds=self.clock_error)
        scrambled = base64.b64encode(
            hashlib.sha1(
                base64.b64decode(get("Nonce"))
                + get("Created").encode()
                + self.password.encode()
            ).digest()
        ).decode()
        return scrambled == get("Password") and abs(now - created) < timedelta(
            seconds=60
        )

    def _time(self) -> str:
        now = datetime.now(UTC) + timedelta(seconds=self.clock_error)
        return (
            "<tds:GetSystemDateAndTimeResponse><tds:SystemDateAndTime>"
            "<tt:DateTimeType>NTP</tt:DateTimeType><tt:DaylightSavings>false"
            "</tt:DaylightSavings><tt:UTCDateTime><tt:Time>"
            f"<tt:Hour>{now.hour}</tt:Hour><tt:Minute>{now.minute}</tt:Minute>"
            f"<tt:Second>{now.second}</tt:Second></tt:Time><tt:Date>"
            f"<tt:Year>{now.year}</tt:Year><tt:Month>{now.month}</tt:Month>"
            f"<tt:Day>{now.day}</tt:Day></tt:Date></tt:UTCDateTime>"
            "</tds:SystemDateAndTime></tds:GetSystemDateAndTimeResponse>"
        )

    def _services(self) -> str:
        address = f"http://{self.host}:{self.onvif_port}/onvif/device_service"
        return (
            "<tds:GetServicesResponse>"
            + "".join(
                f"<tds:Service><tds:Namespace>{_NAMES[name]}</tds:Namespace>"
                f"<tds:XAddr>{address}</tds:XAddr><tds:Version><tt:Major>2</tt:Major>"
                "<tt:Minor>0</tt:Minor></tds:Version></tds:Service>"
                for name in _SERVICES
            )
            + "</tds:GetServicesResponse>"
        )

    def _capabilities(self) -> str:
        address = f"http://{self.host}:{self.onvif_port}/onvif/device_service"
        return (
            "<tds:GetCapabilitiesResponse><tds:Capabilities><tt:Device>"
            f"<tt:XAddr>{address}</tt:XAddr></tt:Device></tds:Capabilities>"
            "</tds:GetCapabilitiesResponse>"
        )

    def _profiles(self) -> str:
        moving = ""

        if self.turns or self.zooms:
            moving = (
                '<tt:PTZConfiguration token="c"><tt:Name>c</tt:Name><tt:UseCount>1'
                "</tt:UseCount><tt:NodeToken>n</tt:NodeToken>"
                + (
                    "<tt:DefaultContinuousPanTiltVelocitySpace>"
                    f"{_SPACES}/PanTiltSpaces/VelocityGenericSpace"
                    "</tt:DefaultContinuousPanTiltVelocitySpace>"
                    if self.turns
                    else ""
                )
                + (
                    "<tt:DefaultContinuousZoomVelocitySpace>"
                    f"{_SPACES}/ZoomSpaces/VelocityGenericSpace"
                    "</tt:DefaultContinuousZoomVelocitySpace>"
                    if self.zooms
                    else ""
                )
                + "</tt:PTZConfiguration>"
            )

        return (
            '<trt:GetProfilesResponse><trt:Profiles token="p" fixed="true">'
            '<tt:Name>main</tt:Name><tt:VideoEncoderConfiguration token="e">'
            "<tt:Name>e</tt:Name><tt:UseCount>1</tt:UseCount><tt:Encoding>H264"
            "</tt:Encoding><tt:Resolution><tt:Width>1920</tt:Width><tt:Height>1080"
            "</tt:Height></tt:Resolution><tt:Quality>1</tt:Quality><tt:Multicast>"
            "<tt:Address><tt:Type>IPv4</tt:Type></tt:Address><tt:Port>0</tt:Port>"
            "<tt:TTL>1</tt:TTL><tt:AutoStart>false</tt:AutoStart></tt:Multicast>"
            "<tt:SessionTimeout>PT60S</tt:SessionTimeout>"
            f"</tt:VideoEncoderConfiguration>{moving}</trt:Profiles>"
            "</trt:GetProfilesResponse>"
        )

    def _nodes(self) -> str:
        def space(kind: str, group: str) -> str:
            both = "<tt:YRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:YRange>"
            return (
                f"<tt:{kind}><tt:URI>{_SPACES}/{group}/VelocityGenericSpace</tt:URI>"
                "<tt:XRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:XRange>"
                + (both if group == "PanTiltSpaces" else "")
                + f"</tt:{kind}>"
            )

        return (
            '<tptz:GetNodesResponse><tptz:PTZNode token="n"><tt:SupportedPTZSpaces>'
            + (
                space("ContinuousPanTiltVelocitySpace", "PanTiltSpaces")
                if self.turns
                else ""
            )
            + (space("ContinuousZoomVelocitySpace", "ZoomSpaces") if self.zooms else "")
            + "</tt:SupportedPTZSpaces><tt:MaximumNumberOfPresets>8"
            "</tt:MaximumNumberOfPresets><tt:HomeSupported>false</tt:HomeSupported>"
            "</tptz:PTZNode></tptz:GetNodesResponse>"
        )

    # ---- RTSP

    def _talk(self, connection: socket.socket) -> None:
        waiting = b""

        while True:
            more = connection.recv(65536)

            if not more:
                return

            waiting += more

            while waiting:
                if waiting[:1] == b"$":
                    if len(waiting) < 4:
                        break

                    channel, length = struct.unpack(">BH", waiting[1:4])

                    if len(waiting) < 4 + length:
                        break

                    # the third track, and not what's only about the connection
                    if channel == 4:
                        self.heard += length - 12

                    waiting = waiting[4 + length :]
                    continue

                if b"\r\n\r\n" not in waiting:
                    break

                question, _, waiting = waiting.partition(b"\r\n\r\n")
                connection.sendall(self._reply(question.decode()))

    def _reply(self, question: str) -> bytes:
        number = re.search(r"CSeq: *(\d+)", question, re.I)
        head = f"CSeq: {number[1] if number else 0}\r\n"
        method = question.split(" ")[0]

        if method == "OPTIONS":
            return (
                f"RTSP/1.0 200 OK\r\n{head}Public: DESCRIBE, SETUP, PLAY\r\n\r\n"
            ).encode()

        if not self._is_let_in(question, method):
            return (
                f"RTSP/1.0 401 Unauthorized\r\n{head}WWW-Authenticate: Digest "
                'realm="camera", nonce="abc"\r\n\r\n'
            ).encode()

        if method == "DESCRIBE":
            text = (
                "v=0\r\no=- 0 0 IN IP4 0.0.0.0\r\ns=camera\r\nt=0 0\r\n"
                "m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\n"
                "a=control:track1\r\na=recvonly\r\n"
            )

            # it sends none, for which a player would wait
            if self.microphone:
                text += (
                    "m=audio 0 RTP/AVP 8\r\na=rtpmap:8 PCMA/8000\r\n"
                    "a=control:track2\r\na=recvonly\r\n"
                )

            has_track = self.speaker and self.app_password is None

            if has_track and "backchannel" in question:
                text += (
                    "m=audio 0 RTP/AVP 8\r\na=rtpmap:8 PCMA/8000\r\n"
                    "a=control:track3\r\na=sendonly\r\n"
                )

            return (
                f"RTSP/1.0 200 OK\r\n{head}Content-Type: application/sdp\r\n"
                f"Content-Length: {len(text)}\r\n\r\n{text}"
            ).encode()

        if method == "SETUP":
            # always the same channels for a track, so it's clear what arrives there
            track = int(re.search(r"track(\d)", question)[1])  # type: ignore[index]
            channel = 2 * track - 2
            return (
                f"RTSP/1.0 200 OK\r\n{head}Session: 1\r\nTransport: RTP/AVP/TCP;"
                f"unicast;interleaved={channel}-{channel + 1}\r\n\r\n"
            ).encode()

        return f"RTSP/1.0 200 OK\r\n{head}Session: 1\r\n\r\n".encode()

    # ---- The maker's app

    def _talk_to_app(self, reader: IO[bytes], writer: IO[bytes]) -> None:
        assert self.app_password is not None
        secret = hashlib.sha256(self.app_password.encode()).hexdigest().upper()

        while True:
            head = _read_head(reader)

            if head is None:
                return

            login = dict(re.findall(r'(\w+)="?([^",\s]*)"?', head))
            right = _md5(
                f"{_md5(f'admin:TP-LINK IP-Camera:{secret}')}:abc:{login.get('nc')}:"
                f"{login.get('cnonce')}:auth:{_md5('POST:/stream')}"
            )

            if login.get("response") == right:
                break

            if "Authorization" in head:
                self.app_refused += 1

            writer.write(
                b"HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Digest "
                b'realm="TP-LINK IP-Camera", algorithm="MD5", qop="auth", '
                b'nonce="abc", opaque="xyz", encrypt_type="3"\r\n'
                b"Content-Length: 0\r\n\r\n"
            )

        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: multipart/mixed; "
            b"boundary=--device-stream-boundary--\r\nKey-Exchange: "
            b'cipher="AES_128_CBC" username="admin" padding="PKCS7_16" algorithm="MD5" '
            b'nonce="abc" encrypt_type="3"\r\n\r\n'
        )

        while (head := _read_head(reader)) is not None:
            length = re.search(r"Content-Length: *(\d+)", head, re.I)
            body = reader.read(int(length[1])) if length else b""

            if "json" in head:
                answer = b'{"type":"response","params":{"session_id":"1"}}'
                writer.write(
                    b"----device-stream-boundary--\r\nContent-Type: application/json"
                    b"\r\nContent-Length: %d\r\n\r\n%s\r\n" % (len(answer), answer)
                )
            elif "audio" in head:
                self.heard += len(body)

    def _is_let_in(self, question: str, method: str) -> bool:
        login = dict(re.findall(r'(\w+)="([^"]*)"', question))

        def scramble(text: str) -> str:
            return hashlib.md5(text.encode()).hexdigest()

        uri = login.get("uri")
        return login.get("response") == scramble(
            f"{scramble(f'{self.user}:camera:{self.password}')}:abc:"
            f"{scramble(f'{method}:{uri}')}"
        )


def _md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()


def _read_head(reader: IO[bytes]) -> str | None:
    """Read up to the next empty line, but not those that are left from before."""
    lines: list[str] = []

    while line := reader.readline().decode(errors="replace"):
        if line.strip():
            lines.append(line)
        elif lines:
            return "".join(lines)

    return None


def _wrap(body: str) -> str:
    names = " ".join(f'xmlns:{name}="{url}"' for name, url in _NAMES.items())
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><s:Envelope {names}>'
        f"<s:Body>{body}</s:Body></s:Envelope>"
    )


if __name__ == "__main__":
    # its address, and the password for its app if it only lets that one talk
    pretend = RemoteCamera(
        *sys.argv[1:2],
        app_password=next(iter(sys.argv[2:]), None),
        microphone=False,
        ports=(8000, 5599, 8800),
    )
    told, heard = 0, 0

    while True:
        time.sleep(0.5)

        if len(pretend.moves) != told or pretend.heard != heard:
            told, heard = len(pretend.moves), pretend.heard
            print(pretend.moves[-3:], f"{heard} bytes heard", flush=True)
