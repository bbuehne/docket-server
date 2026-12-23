"""Who is calling: from what address, from this server's own page or another,
and in what browser. Read from a request's headers, and only from those a
caller can't have written to pass for someone else."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from fastapi import Request

#: A browser's name, by a mark in its user-agent, first match wins: Edge and
#: Opera also say Chrome, Chrome also says Safari, and iPhone browsers all
#: say Safari.
BROWSERS = (('Edg', 'Edge'), ('OPR/', 'Opera'), ('FxiOS', 'Firefox'), ('Firefox/', 'Firefox'),
            ('CriOS', 'Chrome'), ('Chrome/', 'Chrome'), ('Safari/', 'Safari'),
            # Safari's own version: enough when an old label lost the end.
            ('Version/', 'Safari'))
SYSTEMS = (('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Android', 'Android'), ('Windows', 'Windows'),
           ('CrOS', 'ChromeOS'), ('Macintosh', 'Mac'), ('Linux', 'Linux'))


def browser_name(agent: str, brands: str = '') -> str:
    """A browser's key, named the way a person would say it: "Safari on Mac".
    Short, so it fits where a device is named, such as a trust prompt.
    `brands` is the Sec-CH-UA header, where a Chromium browser names itself:
    Brave says Chrome in its user-agent, but Brave there."""
    browser = 'Brave' if '"Brave"' in brands else next((name for mark, name in BROWSERS if mark in agent), None)
    system = next((name for mark, name in SYSTEMS if mark in agent), None)
    if browser and system:
        return f'{browser} on {system}'
    return browser or (f'A browser on {system}' if system else 'A browser')


def address_of(request: Request, behind_proxy: bool = False, cloudflare: bool = False) -> str:
    """Who is calling, by address. Behind a tunnel or proxy every connection
    comes from it, so a header names the caller, and only one that the caller
    can't write is believed: Cloudflare's own when requests come through
    Cloudflare; else the last address in X-Forwarded-For, which the proxy
    itself added after whatever the caller sent. Either only from this machine,
    or when the server is told it is behind a proxy. (For a proxy on this
    machine uvicorn has already put the address it forwards in
    `request.client`.)"""
    direct = request.client.host if request.client is not None else 'unknown'
    named = None
    if cloudflare and (behind_proxy or is_loopback_address(direct)):
        named = request.headers.get('cf-connecting-ip')
    if not named and behind_proxy:
        named = (request.headers.get('x-forwarded-for') or '').split(',')[-1].strip()
    return one_caller(named or direct)


def one_caller(address: str) -> str:
    """An address as the limits count it: a household or a machine is given a
    whole /64 of IPv6 addresses to use as it likes, so that is one caller."""
    try:
        found = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(found, ipaddress.IPv6Address):
        if found.ipv4_mapped is not None:
            return str(found.ipv4_mapped)
        return str(ipaddress.ip_network((found, 64), strict=False))
    return str(found)


def is_loopback_address(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == 'localhost'


def is_local(request: Request) -> bool:
    """Whether the browser reached this server on its own machine, where a
    cookie can't be marked secure over plain HTTP."""
    host = (request.headers.get('host') or '').rsplit(':', 1)[0].strip('[]')
    return is_loopback_address(host) and request.headers.get('x-forwarded-proto', 'http') != 'https'


def public_base(request: Request) -> str:
    """This server's address as the browser sees it: behind a tunnel or
    proxy, the scheme is the one it forwards."""
    scheme = request.headers.get('x-forwarded-proto') or request.url.scheme
    return f'{scheme}://{request.headers.get("host") or request.url.netloc}'


def same_origin(request: Request) -> bool:
    """Whether a browser request comes from a page this server served. A
    browser always says where a cross-site request comes from, so a request
    that names no origin at all came from a program, not another site."""
    origin = request.headers.get('origin')
    if origin is None:
        return request.headers.get('sec-fetch-site') in (None, 'same-origin', 'none')
    return urlsplit(origin).netloc == request.headers.get('host')
