"""Local checks for STUN parsing and the smoke probe's exit status."""

import io
import socket
import ssl
import struct
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, call, patch

import relay_probe

TRANSACTION = b"0123456789ab"
COOKIE = 0x2112A442
IPV4_ADDRESS = bytes.fromhex("0001f523e112a643")


def attribute(kind: int, value: bytes) -> bytes:
    return struct.pack("!HH", kind, len(value)) + value + bytes(-len(value) % 4)


def reply(
    attributes: bytes,
    *,
    message_type: int = 0x0101,
    cookie: int = COOKIE,
    transaction: bytes = TRANSACTION,
    length: int | None = None,
) -> bytes:
    return struct.pack("!HHI12s", message_type, len(attributes) if length is None else length, cookie, transaction) + (
        attributes
    )


class BindingResponseTests(unittest.TestCase):
    def test_ipv4_mapping_with_padded_optional_attribute(self) -> None:
        software = struct.pack("!HH", 0x8022, 3) + b"app\xff"
        packet = reply(software + attribute(0x0020, IPV4_ADDRESS))
        self.assertEqual(relay_probe.parse_binding_response(packet, TRANSACTION), ("192.0.2.1", 54321))

    def test_first_mapped_address_is_used(self) -> None:
        packet = reply(attribute(0x0020, IPV4_ADDRESS) + attribute(0x0020, bytes(8)))
        self.assertEqual(relay_probe.parse_binding_response(packet, TRANSACTION), ("192.0.2.1", 54321))

    def test_rejects_invalid_binding_responses(self) -> None:
        valid_attribute = attribute(0x0020, IPV4_ADDRESS)
        valid_reply = reply(valid_attribute)
        cases = [
            (valid_reply[:19], "truncated STUN header"),
            (reply(valid_attribute, message_type=0x0111), "Binding success response"),
            (reply(valid_attribute, message_type=0x0103), "Binding success response"),
            (reply(valid_attribute, cookie=0), "invalid STUN cookie"),
            (reply(valid_attribute, transaction=b"abcdefghijkl"), "transaction ID mismatch"),
            (reply(valid_attribute, length=16), "invalid STUN message length"),
            (valid_reply + bytes(4), "invalid STUN message length"),
            (reply(valid_attribute + bytes(1)), "invalid STUN message length"),
            (reply(valid_attribute + struct.pack("!HH", 0x8022, 5) + b"abcd"), "truncated STUN attribute"),
            (reply(struct.pack("!HH", 0x8022, 3) + b"app"), "invalid STUN message length"),
            (reply(attribute(0x0001, IPV4_ADDRESS)), "missing STUN XOR-MAPPED-ADDRESS"),
            (reply(attribute(0x0020, b"")), "expected an IPv4 STUN XOR-MAPPED-ADDRESS"),
            (reply(attribute(0x0020, IPV4_ADDRESS[:-1])), "expected an IPv4 STUN XOR-MAPPED-ADDRESS"),
            (reply(attribute(0x0020, b"\x00\x02" + bytes(18))), "expected an IPv4 STUN XOR-MAPPED-ADDRESS"),
        ]
        for packet, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                relay_probe.parse_binding_response(packet, TRANSACTION)


class SmokeProbeTests(unittest.TestCase):
    def test_https_checks_one_origin_and_rejects_redirects(self) -> None:
        for status in (200, 302):
            output = io.StringIO()
            with (
                self.subTest(status=status),
                patch("http.client.HTTPSConnection") as https,
                patch("urllib.request.urlopen", side_effect=AssertionError("expected direct HTTPS")),
                redirect_stdout(output),
            ):
                connection = https.return_value
                connection.sock = Mock(spec=ssl.SSLSocket)
                connection.sock.version.return_value = "TLSv1.3"
                connection.sock.getpeercert.return_value = b"test certificate"
                response = connection.getresponse.return_value.__enter__.return_value
                response.status = status
                response.read.return_value = b"<title>GLKVM</title>"
                if status == 200:
                    relay_probe.probe_https("relay.example", 8443)
                    response.read.assert_called_once_with(4096)
                    self.assertIn("https 8443: 200, title 'GLKVM'", output.getvalue())
                else:
                    with self.assertRaisesRegex(ValueError, "expected HTTP 200, got 302"):
                        relay_probe.probe_https("relay.example", 8443)
                    response.read.assert_not_called()

                context = https.call_args.kwargs["context"]
                https.assert_called_once_with("relay.example", 8443, context=context, timeout=10)
                self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
                self.assertFalse(context.check_hostname)
                self.assertEqual(context.verify_mode, ssl.CERT_NONE)
                connection.request.assert_called_once_with("GET", "/")
                connection.close.assert_called_once_with()
                response.getheader.assert_not_called()

    def test_stun_probe_uses_the_expected_udp_peer_and_transaction(self) -> None:
        with (
            patch.object(relay_probe.os, "urandom", return_value=TRANSACTION),
            patch.object(relay_probe.socket, "socket") as udp_socket,
        ):
            connection = udp_socket.return_value.__enter__.return_value
            connection.recv.return_value = reply(attribute(0x0020, IPV4_ADDRESS))
            self.assertEqual(relay_probe.probe_stun("relay.example", 43478), ("192.0.2.1", 54321))
            udp_socket.assert_called_once_with(socket.AF_INET, socket.SOCK_DGRAM)
            connection.connect.assert_called_once_with(("relay.example", 43478))
            connection.send.assert_called_once_with(struct.pack("!HHI12s", 0x0001, 0, COOKIE, TRANSACTION))

    def test_cli_port_defaults_and_overrides(self) -> None:
        cases = [
            ([], (443, 5912, 10443, 3478)),
            (
                ["--web-port", "8443", "--device-port", "15912", "--proxy-port", "9443", "--turn-port", "43478"],
                (8443, 15912, 9443, 43478),
            ),
        ]
        for flags, ports in cases:
            with (
                self.subTest(flags=flags),
                patch.object(relay_probe, "probe_https") as https,
                patch.object(relay_probe.socket, "create_connection") as tcp,
                patch.object(relay_probe, "probe_stun", return_value=("192.0.2.1", 54321)) as stun,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(relay_probe.main(["relay.example", *flags]), 0)
                https.assert_called_once_with("relay.example", ports[0])
                self.assertEqual(tcp.call_args_list, [call(("relay.example", port), timeout=5) for port in ports[1:3]])
                stun.assert_called_once_with("relay.example", ports[3])

    def test_stun_failure_makes_the_smoke_probe_fail(self) -> None:
        errors = io.StringIO()
        with (
            patch.object(relay_probe, "probe_https"),
            patch.object(relay_probe.socket, "create_connection"),
            patch.object(relay_probe, "probe_stun", side_effect=ValueError("missing STUN XOR-MAPPED-ADDRESS")),
            redirect_stdout(io.StringIO()),
            redirect_stderr(errors),
        ):
            self.assertEqual(relay_probe.main(["relay.example"]), 1)
        self.assertIn("missing STUN XOR-MAPPED-ADDRESS", errors.getvalue())
