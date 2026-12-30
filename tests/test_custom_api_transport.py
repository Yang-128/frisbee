import socket
import unittest
from unittest.mock import Mock, patch

import httpcore
import httpx
import openai

import custom_api_connections as custom
import provider_credentials
import providers
from custom_api_transport import ValidatedHTTPTransport, ValidatedSyncBackend


def _dns_answer(address):
    ip = address.split("%", 1)[0]
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    sockaddr = (ip, 443, 0, 0) if family == socket.AF_INET6 else (ip, 443)
    return (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)


class _FakeTLSStream:
    def __init__(self):
        self.server_hostname = None
        self.response = bytearray(
            b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        )

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        self.server_hostname = server_hostname
        if not ssl_context.check_hostname or ssl_context.verify_mode == 0:
            raise AssertionError("TLS hostname verification must remain enabled.")
        return self

    def write(self, buffer, timeout=None):
        return len(buffer)

    def read(self, max_bytes, timeout=None):
        if not self.response:
            return b""
        data = bytes(self.response[:max_bytes])
        del self.response[:max_bytes]
        return data

    def close(self):
        return None

    def get_extra_info(self, info):
        return None


class ValidatedSyncBackendTests(unittest.TestCase):
    def backend_for(self, addresses, connector=None):
        resolver = Mock(return_value=[_dns_answer(item) for item in addresses])
        connector = connector or Mock(return_value=object())
        return ValidatedSyncBackend(resolver=resolver, connector=connector), resolver, connector

    def test_public_ipv4_is_pinned(self):
        backend, resolver, connector = self.backend_for(["93.184.216.34"])
        stream = backend.connect_tcp("api.example.com", 443)
        self.assertIsNotNone(stream)
        self.assertEqual(connector.call_args.args[0], "93.184.216.34")
        self.assertEqual(resolver.call_args.args[:2], ("api.example.com", 443))

    def test_public_ipv6_is_pinned(self):
        backend, _resolver, connector = self.backend_for(["2606:4700:4700::1111"])
        backend.connect_tcp("api.example.com", 443)
        self.assertEqual(connector.call_args.args[0], "2606:4700:4700::1111")

    def test_all_restricted_address_classes_are_rejected(self):
        blocked = (
            "127.0.0.1", "::1",
            "10.1.2.3", "172.16.0.1", "192.168.1.2",
            "fc00::1", "fd12:3456::1",
            "169.254.169.254", "fe80::1",
            "224.0.0.1", "ff02::1",
            "0.0.0.0", "::",
            "192.0.2.1", "198.51.100.1", "203.0.113.1", "2001:db8::1",
            "100.64.0.1", "198.18.0.1",
            "::ffff:127.0.0.1", "::ffff:8.8.8.8",
        )
        for address in blocked:
            with self.subTest(address=address):
                backend, _resolver, connector = self.backend_for([address])
                with self.assertRaises(httpcore.ConnectError):
                    backend.connect_tcp("api.example.com", 443)
                connector.assert_not_called()

    def test_hostname_resolving_to_private_loopback_or_link_local_is_rejected(self):
        for address in ("10.0.0.5", "127.0.0.1", "169.254.169.254", "fe80::1"):
            with self.subTest(address=address):
                backend, _resolver, connector = self.backend_for([address])
                with self.assertRaises(httpcore.ConnectError):
                    backend.connect_tcp("vendor.example.com", 443)
                connector.assert_not_called()

    def test_mixed_public_and_private_answers_are_rejected_before_connect(self):
        backend, _resolver, connector = self.backend_for(
            ["93.184.216.34", "10.0.0.1"]
        )
        with self.assertRaises(httpcore.ConnectError):
            backend.connect_tcp("vendor.example.com", 443)
        connector.assert_not_called()

    def test_mixed_public_ipv4_and_restricted_ipv6_are_rejected(self):
        backend, _resolver, connector = self.backend_for(
            ["93.184.216.34", "fe80::1"]
        )
        with self.assertRaises(httpcore.ConnectError):
            backend.connect_tcp("vendor.example.com", 443)
        connector.assert_not_called()

    def test_numeric_ip_encodings_are_checked_after_system_resolution(self):
        # The host spelling is not trusted. The OS resolver may interpret
        # legacy integer, short IPv4, or hexadecimal forms as numeric IPs.
        for numeric_host in ("127.1", "2130706433", "0x7f000001", "0177.0.0.1"):
            with self.subTest(host=numeric_host):
                resolver = Mock(return_value=[_dns_answer("127.0.0.1")])
                connector = Mock()
                backend = ValidatedSyncBackend(resolver=resolver, connector=connector)
                with self.assertRaises(httpcore.ConnectError):
                    backend.connect_tcp(numeric_host, 443)
                connector.assert_not_called()

    def test_dns_rebinding_between_connections_fails_closed(self):
        resolver = Mock(side_effect=[
            [_dns_answer("93.184.216.34")],
            [_dns_answer("127.0.0.1")],
        ])
        connector = Mock(return_value=object())
        backend = ValidatedSyncBackend(resolver=resolver, connector=connector)

        backend.connect_tcp("rebind.example.com", 443)
        with self.assertRaises(httpcore.ConnectError):
            backend.connect_tcp("rebind.example.com", 443)

        self.assertEqual(connector.call_count, 1)
        self.assertEqual(connector.call_args.args[0], "93.184.216.34")

    def test_connect_fallback_uses_only_addresses_from_validated_answer_set(self):
        resolver = Mock(return_value=[
            _dns_answer("93.184.216.34"),
            _dns_answer("1.1.1.1"),
        ])
        connector = Mock(side_effect=[httpcore.ConnectError("unavailable"), object()])
        backend = ValidatedSyncBackend(resolver=resolver, connector=connector)

        stream = backend.connect_tcp("vendor.example.com", 443)

        self.assertIsNotNone(stream)
        self.assertEqual(
            [call.args[0] for call in connector.call_args_list],
            ["93.184.216.34", "1.1.1.1"],
        )
        resolver.assert_called_once()

    def test_resolution_failure_and_empty_answers_fail_closed(self):
        for resolver in (
            Mock(side_effect=OSError("secret dns detail")),
            Mock(return_value=[]),
        ):
            connector = Mock()
            backend = ValidatedSyncBackend(resolver=resolver, connector=connector)
            with self.assertRaises(httpcore.ConnectError):
                backend.connect_tcp("vendor.example.com", 443)
            connector.assert_not_called()

    def test_ipv6_scoped_destination_is_rejected(self):
        resolver = Mock(return_value=[
            (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "",
             ("2606:4700:4700::1111%en0", 443, 0, 3)),
        ])
        connector = Mock()
        backend = ValidatedSyncBackend(resolver=resolver, connector=connector)
        with self.assertRaises(httpcore.ConnectError):
            backend.connect_tcp("vendor.example.com", 443)
        connector.assert_not_called()

    def test_tls_uses_original_hostname_after_connecting_to_pinned_ip(self):
        stream = _FakeTLSStream()
        resolver = Mock(return_value=[_dns_answer("93.184.216.34")])
        connector = Mock(return_value=stream)
        transport = ValidatedHTTPTransport(resolver=resolver, connector=connector)
        try:
            with httpx.Client(
                transport=transport,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = client.get("https://api.example.com/v1/models")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(connector.call_args.args[0], "93.184.216.34")
            self.assertEqual(stream.server_hostname, "api.example.com")
        finally:
            transport.close()


class CredentialedTransportBoundaryTests(unittest.TestCase):
    def _private_transport(self):
        resolver = Mock(return_value=[_dns_answer("10.0.0.8")])
        connector = Mock()
        return (
            ValidatedHTTPTransport(resolver=resolver, connector=connector),
            resolver,
            connector,
        )

    def test_credential_validation_never_connects_to_private_dns_answer(self):
        transport, resolver, connector = self._private_transport()
        with patch.object(
            provider_credentials,
            "ValidatedHTTPTransport",
            return_value=transport,
        ):
            with self.assertRaises(provider_credentials.CredentialValidationError) as raised:
                provider_credentials.validate_provider_key(
                    "custom-test",
                    "credential-must-not-be-sent",
                    custom_endpoint="https://api.example.com/v1",
                )
        self.assertEqual(raised.exception.status_code, 503)
        resolver.assert_called_once()
        connector.assert_not_called()
        transport.close()

    def test_inference_never_connects_to_private_dns_answer_with_credentials(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(
                custom, "CONFIG_PATH", Path(directory) / "custom.json"
            ):
                record = custom.create_custom_api_connection({
                    "name": "Private Gateway Test",
                    "base_url": "https://api.example.com/v1",
                    "model_ids": ["model-a"],
                    "default_model": "model-a",
                    "supports_tools": True,
                    "supports_image": False,
                    "enabled": True,
                })
                connection_id = record["id"]
                with (
                    patch.dict(providers.SESSION_PROVIDER_KEYS, {
                        connection_id: "credential-must-not-be-sent"
                    }, clear=True),
                    patch.dict(providers.SESSION_PROVIDER_VALIDATION, {
                        connection_id: "verified"
                    }, clear=True),
                ):
                    transport, resolver, connector = self._private_transport()
                    with patch.object(
                        providers,
                        "ValidatedHTTPTransport",
                        return_value=transport,
                    ):
                        client = providers.get_provider_client(connection_id)
                    try:
                        with self.assertRaises(providers.CustomAPIRequestError) as captured:
                            client.chat.completions.create(
                                model="model-a",
                                messages=[{"role": "user", "content": "transport boundary"}],
                            )
                        self.assertEqual(captured.exception.sdk_error_type, "APIConnectionError")
                        resolver.assert_called_once()
                        connector.assert_not_called()
                    finally:
                        client.close()
                        transport.close()


if __name__ == "__main__":
    unittest.main()
