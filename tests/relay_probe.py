"""Check the relay's HTTPS console, TCP listeners and IPv4 STUN binding."""

import argparse
import http.client
import os
import socket
import ssl
import struct
import sys
from contextlib import closing
from http import HTTPStatus

STUN_HEADER = struct.Struct("!HHI12s")
STUN_ATTRIBUTE_HEADER = struct.Struct("!HH")
STUN_IPV4_ADDRESS = struct.Struct("!xBHI")
STUN_COOKIE = 0x2112A442
BINDING_REQUEST = 0x0001
BINDING_SUCCESS = 0x0101
XOR_MAPPED_ADDRESS = 0x0020


def parse_binding_response(packet: bytes, transaction_id: bytes) -> tuple[str, int]:
    """Read the IPv4 XOR-MAPPED-ADDRESS in an RFC 8489 Binding success response."""
    if len(packet) < STUN_HEADER.size:
        raise ValueError("truncated STUN header")
    message_type, length, cookie, reply_id = STUN_HEADER.unpack_from(packet)
    if message_type != BINDING_SUCCESS:
        raise ValueError("expected a STUN Binding success response")
    if cookie != STUN_COOKIE:
        raise ValueError("invalid STUN cookie")
    if reply_id != transaction_id:
        raise ValueError("STUN transaction ID mismatch")
    if length % 4 or STUN_HEADER.size + length != len(packet):
        raise ValueError("invalid STUN message length")

    mapped_address = None
    offset = STUN_HEADER.size
    while offset < len(packet):
        attribute, size = STUN_ATTRIBUTE_HEADER.unpack_from(packet, offset)
        start = offset + STUN_ATTRIBUTE_HEADER.size
        offset = start + size + (-size % 4)
        if offset > len(packet):
            raise ValueError("truncated STUN attribute")
        if attribute == XOR_MAPPED_ADDRESS and mapped_address is None:
            mapped_address = packet[start : start + size]

    if mapped_address is None:
        raise ValueError("missing STUN XOR-MAPPED-ADDRESS")
    if len(mapped_address) != STUN_IPV4_ADDRESS.size or mapped_address[1] != 1:
        raise ValueError("expected an IPv4 STUN XOR-MAPPED-ADDRESS")
    _, masked_port, masked_ip = STUN_IPV4_ADDRESS.unpack(mapped_address)
    ip = socket.inet_ntoa(struct.pack("!I", masked_ip ^ STUN_COOKIE))
    return ip, masked_port ^ (STUN_COOKIE >> 16)


def probe_https(host: str, port: int) -> None:
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    # The smoke test supports the self-signed certificate of a fresh install.
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with closing(http.client.HTTPSConnection(host, port, context=ctx, timeout=10)) as connection:
        connection.connect()
        tls = connection.sock
        assert isinstance(tls, ssl.SSLSocket)
        tls_version = tls.version()
        cert = tls.getpeercert(binary_form=True)
        connection.request("GET", "/")
        with connection.getresponse() as response:
            if response.status != HTTPStatus.OK:
                raise ValueError(f"HTTPS {port}: expected HTTP 200, got {response.status}")
            body = response.read(4096).decode("utf-8", "replace")
            title = body.split("<title>")[1].split("</title>")[0] if "<title>" in body else "(no title)"
            print(f"https {port}: {response.status}, title {title!r}")
        print(f"tls {port}: {tls_version}, peer certificate {len(cert)} bytes")


def probe_stun(host: str, port: int) -> tuple[str, int]:
    transaction_id = os.urandom(12)
    request = STUN_HEADER.pack(BINDING_REQUEST, 0, STUN_COOKIE, transaction_id)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
        connection.settimeout(5)
        connection.connect((host, port))
        connection.send(request)
        return parse_binding_response(connection.recv(65535), transaction_id)


def port_number(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be from 1 to 65535")
    return port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("--web-port", type=port_number, default=443)
    parser.add_argument("--device-port", type=port_number, default=5912)
    parser.add_argument("--proxy-port", type=port_number, default=10443)
    parser.add_argument("--turn-port", type=port_number, default=3478)
    args = parser.parse_args(argv)
    try:
        probe_https(args.host, args.web_port)
        for port in (args.device_port, args.proxy_port):
            with socket.create_connection((args.host, port), timeout=5):
                print(f"tcp {port}: open")
        ip, port = probe_stun(args.host, args.turn_port)
    except http.client.HTTPException:
        print("relay probe failed: invalid HTTPS response", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"relay probe failed: {exc}", file=sys.stderr)
        return 1
    print(f"stun udp {args.turn_port}: binding success=True, mapped {ip}:{port}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
