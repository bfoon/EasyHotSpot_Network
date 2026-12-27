"""Git and the box's own certificate. Nobody outside vouches for a box in an office, so git refuses its https address
("SSL certificate problem: self-signed certificate"). Switching git's check off would trust anybody who pretends to be
the box. Instead the computer is told the box's own key: git then talks to this box and to nothing else.

The settings are for that address only; every other site is checked as always."""
import base64
import hashlib
import ipaddress
import re
import socket
import ssl

from django.core.cache import cache

KEY = "forge:tls-pin"


def _certificate():
    """What the box's web server shows (the web app itself may not read the file)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    with socket.create_connection(("127.0.0.1", 443), timeout=3) as s, ctx.wrap_socket(s) as t:
        return t.getpeercert(binary_form=True)


def pin():
    """"sha256//…" of the box's key, or "" when its certificate is a public one (git trusts that) or there is none."""
    got = cache.get(KEY)
    if got is None:
        try:
            from cryptography import x509
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
            c = x509.load_der_x509_certificate(_certificate())
            got = "" if c.issuer != c.subject else "sha256//" + base64.b64encode(hashlib.sha256(
                c.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).digest()).decode()
        except Exception:                                  # noqa: BLE001 - no https on this box: nothing to trust
            got = ""
        cache.set(KEY, got, 600)
    return got


def direct(host):
    """Is this address the box itself (and not a public name with a certificate of its own in front of it)?"""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return "." not in host or host.endswith((".lan", ".local", ".home", ".internal"))


def settings(host, port=""):
    """[(git setting, value)] that make git on a computer trust exactly this box; [] when nothing is needed."""
    p = pin() if direct(host) else ""
    if not p:
        return []
    box = f"https://{host}{':' + port if port else ''}"
    return [(f"http.{box}/.sslVerify", "false"), (f"http.{box}/.pinnedPubkey", p),
            # Git for Windows keeps passwords with a helper of its own, which first calls the address to guess what it is
            # and stumbles over the certificate: told what the box is, it calls nobody and asks for name and password
            (f"credential.{box}.provider", "generic"), (f"credential.{box}.allowWindowsAuth", "false")]


def commands(host, port=""):
    """The same as lines to run once, in any terminal."""
    return [f'git config --global {k} "{v}"' if v.startswith("sha256") else f"git config --global {k} {v}" for k, v in settings(host, port)]


def here(request):
    """(host, port) of the address a page was opened at, for the two above."""
    host, _, port = request.get_host().rpartition(":") if re.search(r":\d+$", request.get_host()) else (request.get_host(), "", "")
    return host.strip("[]"), port
