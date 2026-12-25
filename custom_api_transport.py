"""Connection-boundary DNS validation for credentialed custom API requests.

The resolver validates every A/AAAA answer and passes a selected numeric IP
address to the socket backend. HTTPcore retains the original URL authority for
TLS hostname verification and SNI, so DNS is not resolved again between
validation and TCP connection.
"""
import ipaddress
import socket

import httpcore
import httpx


class ValidatedSyncBackend(httpcore.SyncBackend):
    """Resolve, validate, and pin public destinations for each TCP connection."""

    def __init__(self, *, resolver=None, connector=None):
        self._resolver = resolver or socket.getaddrinfo
        self._connector = connector

    @staticmethod
    def _public_address(family, sockaddr):
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise httpcore.ConnectError("The destination address family is unsupported.")
        if not isinstance(sockaddr, tuple) or not sockaddr:
            raise httpcore.ConnectError("The destination address is invalid.")

        raw_address = sockaddr[0]
        if not isinstance(raw_address, str) or not raw_address:
            raise httpcore.ConnectError("The destination address is invalid.")
        if "%" in raw_address:
            # Scoped IPv6 addresses are not accepted for outbound custom APIs.
            raise httpcore.ConnectError("Scoped destination addresses are not allowed.")

        try:
            address = ipaddress.ip_address(raw_address)
        except ValueError:
            raise httpcore.ConnectError("The destination address is invalid.") from None

        if family == socket.AF_INET and not isinstance(address, ipaddress.IPv4Address):
            raise httpcore.ConnectError("The destination address family is invalid.")
        if family == socket.AF_INET6 and not isinstance(address, ipaddress.IPv6Address):
            raise httpcore.ConnectError("The destination address family is invalid.")

        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            raise httpcore.ConnectError("IPv4-mapped IPv6 destinations are not allowed.")

        if (
            not address.is_global
            or address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            raise httpcore.ConnectError(
                "The custom API hostname resolves to a restricted network address."
            )
        return address

    def _resolve_and_validate(self, host, port):
        try:
            answers = self._resolver(
                host,
                port,
                family=socket.AF_UNSPEC,
                type=socket.SOCK_STREAM,
                proto=socket.IPPROTO_TCP,
            )
        except Exception:
            raise httpcore.ConnectError("Could not resolve the custom API hostname.") from None

        if not isinstance(answers, (list, tuple)) or not answers:
            raise httpcore.ConnectError("The custom API hostname has no usable addresses.")

        addresses = []
        for answer in answers:
            if not isinstance(answer, (list, tuple)) or len(answer) < 5:
                raise httpcore.ConnectError("The DNS response is malformed.")
            family, _socktype, _protocol, _canonical_name, sockaddr = answer[:5]
            address = self._public_address(family, sockaddr)
            if address not in addresses:
                addresses.append(address)

        if not addresses:
            raise httpcore.ConnectError("The custom API hostname has no usable addresses.")
        # Every answer is checked before any socket is opened. A mixed
        # public/private A/AAAA response is rejected as a whole.
        return addresses

    def connect_tcp(
        self,
        host,
        port,
        timeout=None,
        local_address=None,
        socket_options=None,
    ):
        addresses = self._resolve_and_validate(host, port)
        last_error = None

        # All candidate addresses were validated as one DNS answer set. A
        # connection fallback can therefore only try another already-pinned
        # public IP; it never asks the resolver again or retries an unchecked
        # hostname. The pool and SDK are also configured with zero retries.
        for address in addresses:
            pinned_host = str(address)
            try:
                if self._connector is not None:
                    return self._connector(
                        pinned_host, port, timeout, local_address, socket_options
                    )
                return super().connect_tcp(
                    pinned_host, port, timeout, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                last_error = error
            except OSError:
                last_error = httpcore.ConnectError("Could not connect to the validated destination.")

        if last_error is not None:
            raise last_error
        raise httpcore.ConnectError("Could not connect to the validated destination.")


class ValidatedHTTPTransport(httpx.HTTPTransport):
    """HTTPX transport that pins every custom-host TCP connection to validated DNS."""

    def __init__(self, *, resolver=None, connector=None, verify=True, limits=None):
        limits = limits or httpx.Limits()
        super().__init__(
            verify=verify,
            trust_env=False,
            http1=True,
            http2=False,
            limits=limits,
            retries=0,
        )

        # Preserve HTTPX's normal TLS context (CA roots, hostname checking and
        # certificate configuration). Replacing only the network backend keeps
        # HTTPcore's origin hostname for SNI and certificate verification.
        ssl_context = self._pool._ssl_context
        self._pool.close()
        self._pool = httpcore.ConnectionPool(
            ssl_context=ssl_context,
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            http1=True,
            http2=False,
            retries=0,
            network_backend=ValidatedSyncBackend(
                resolver=resolver,
                connector=connector,
            ),
        )
