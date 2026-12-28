import json
import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

import httpx
import custom_api_connections as custom
import provider_credentials
import providers


class CustomAPIConnectionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = patch.object(
            custom, "CONFIG_PATH", Path(self.directory.name) / "custom.json"
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        for mapping in (providers.SESSION_PROVIDER_KEYS,
                        providers.SESSION_PROVIDER_VALIDATION):
            patcher = patch.dict(mapping, {}, clear=True)
            patcher.start()
            self.addCleanup(patcher.stop)

        patcher = patch("providers.read_saved_credential", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def payload(self, **overrides):
        value = {
            "name": "Private Gateway",
            "base_url": "https://api.example.com/v1",
            "model_ids": ["vendor/model-a", "model-b"],
            "default_model": "vendor/model-a",
            "supports_tools": True,
            "supports_image": False,
            "enabled": True,
        }
        value.update(overrides)
        return value

    def test_create_roundtrip_and_private_file_permissions(self):
        record = custom.create_custom_api_connection(self.payload())
        self.assertTrue(record["id"].startswith("custom-"))
        self.assertEqual(record["protocol"], custom.PROTOCOL)
        self.assertEqual(custom.get_custom_api_connection(record["id"]), record)
        self.assertEqual(
            os.stat(custom.CONFIG_PATH).st_mode & 0o777, 0o600
        )
        self.assertEqual(
            [item["id"] for item in custom.list_custom_api_connections()],
            [record["id"]],
        )

    def test_update_and_delete(self):
        record = custom.create_custom_api_connection(self.payload())
        previous, updated = custom.update_custom_api_connection(
            record["id"],
            self.payload(name="Updated Gateway", enabled=False),
        )
        self.assertEqual(previous["name"], "Private Gateway")
        self.assertEqual(updated["name"], "Updated Gateway")
        self.assertFalse(updated["enabled"])
        self.assertTrue(custom.delete_custom_api_connection(record["id"]))
        self.assertFalse(custom.delete_custom_api_connection(record["id"]))
        self.assertEqual(custom.list_custom_api_connections(), [])

    def test_missing_tool_capability_defaults_to_false(self):
        clean = custom.validate_custom_api_connection({
            "name": "Conservative Gateway",
            "base_url": "https://api.example.com/v1",
            "model_ids": ["model-a"],
        })
        self.assertFalse(clean["supports_tools"])
        self.assertFalse(clean["supports_image"])

    def test_explicit_tool_capability_true_and_false_are_preserved(self):
        for declared, expected in ((True, True), (False, False)):
            with self.subTest(declared=declared):
                clean = custom.validate_custom_api_connection(
                    self.payload(supports_tools=declared)
                )
                self.assertIs(clean["supports_tools"], expected)

    def test_legacy_saved_profile_without_capability_fields_loads_conservatively(self):
        connection_id = custom.new_connection_id()
        legacy = {
            "id": connection_id,
            "name": "Legacy Gateway",
            "protocol": custom.PROTOCOL,
            "base_url": "https://api.example.com/v1",
            "model_ids": ["model-a"],
            "default_model": "model-a",
            "enabled": True,
        }
        custom.CONFIG_PATH.write_text(
            json.dumps({"version": 1, "connections": [legacy]}),
            encoding="utf-8",
        )
        loaded = custom.get_custom_api_connection(connection_id)
        self.assertFalse(loaded["supports_tools"])
        self.assertFalse(loaded["supports_image"])
        self.assertEqual(custom.list_custom_api_connections(), [loaded])

    def test_explicit_capabilities_survive_create_edit_reload_and_restart(self):
        record = custom.create_custom_api_connection(
            self.payload(supports_tools=True, supports_image=False)
        )
        loaded = custom.get_custom_api_connection(record["id"])
        self.assertIs(loaded["supports_tools"], True)
        self.assertIs(loaded["supports_image"], False)

        _previous, updated = custom.update_custom_api_connection(
            record["id"], self.payload(supports_tools=False, supports_image=True)
        )
        self.assertIs(updated["supports_tools"], False)
        self.assertIs(updated["supports_image"], True)

        # Registry reload and a simulated process restart both reconstruct
        # capabilities from durable metadata, without an in-memory default.
        custom.PROFILE_GENERATIONS.clear()
        after_restart = custom.get_custom_api_connection(record["id"])
        self.assertIs(after_restart["supports_tools"], False)
        self.assertIs(after_restart["supports_image"], True)
        self.assertEqual(custom.list_custom_api_connections(), [after_restart])

    def test_default_model_uses_first_configured_model(self):
        clean = custom.validate_custom_api_connection(
            self.payload(default_model="")
        )
        self.assertEqual(clean["default_model"], "vendor/model-a")

    def test_rejects_invalid_model_ids_and_defaults(self):
        for model_ids in ([], ["good", "good"], [" bad"], ["bad model"], [1]):
            with self.subTest(model_ids=model_ids):
                with self.assertRaises(custom.CustomAPIConnectionError):
                    custom.validate_custom_api_connection(
                        self.payload(model_ids=model_ids)
                    )
        with self.assertRaises(custom.CustomAPIConnectionError):
            custom.validate_custom_api_connection(
                self.payload(default_model="not-configured")
            )

    def test_rejects_unexpected_configuration_fields(self):
        value = self.payload(api_key="must-not-be-stored")
        with self.assertRaises(custom.CustomAPIConnectionError):
            custom.validate_custom_api_connection(value)

    def test_rejects_non_boolean_capabilities(self):
        with self.assertRaises(custom.CustomAPIConnectionError):
            custom.validate_custom_api_connection(
                self.payload(supports_tools="yes")
            )

    def test_accepts_public_https_endpoint_and_normalizes_trailing_slash(self):
        self.assertEqual(
            custom.validate_base_url("https://api.example.com/v1/"),
            "https://api.example.com/v1",
        )

    def test_rejects_numeric_host_spellings_and_ipv4_mapped_ipv6(self):
        for endpoint in (
            "https://127.1/v1",
            "https://2130706433/v1",
            "https://0x7f000001/v1",
            "https://0177.0.0.1/v1",
            "https://[::ffff:127.0.0.1]/v1",
        ):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(custom.CustomAPIConnectionError):
                    custom.validate_base_url(endpoint)

    def test_canonicalizes_idna_hostname_and_public_ipv6(self):
        self.assertEqual(
            custom.validate_base_url("https://XN--BCHER-KVA.example./v1/"),
            "https://xn--bcher-kva.example/v1",
        )
        self.assertEqual(
            custom.validate_base_url("https://[2606:4700:4700::1111]/v1"),
            "https://[2606:4700:4700::1111]/v1",
        )

    def test_rejects_unsafe_or_ambiguous_endpoints(self):
        endpoints = (
            "http://api.example.com/v1",
            "https://user:pass@api.example.com/v1",
            "https://api.example.com/v1?token=secret",
            "https://api.example.com/v1#fragment",
            "https://localhost/v1",
            "https://service.local/v1",
            "https://api.example.test/v1",
            "https://127.0.0.1/v1",
            "https://192.168.1.10/v1",
            "https://169.254.169.254/latest",
            "https://api.example.com/v1/../admin",
            "https://api.example.com/v1/%252e%252e/admin",
            "https://api.example.com:99999/v1",
            "https://api.example.com:/v1",
            "https://api.example.com/v1/\nmodels",
        )
        for endpoint in endpoints:
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(custom.CustomAPIConnectionError):
                    custom.validate_base_url(endpoint)

    def test_custom_inference_client_uses_connection_bound_dns_transport(self):
        record = custom.create_custom_api_connection(self.payload())
        custom_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[custom_id] = "test-api-key"
        providers.SESSION_PROVIDER_VALIDATION[custom_id] = "verified"

        with (
            patch("providers.ValidatedHTTPTransport") as transport,
            patch("providers.httpx.Client") as http_client,
            patch("providers.OpenAI") as sdk,
        ):
            providers.get_provider_client(custom_id)

        kwargs = sdk.call_args.kwargs
        self.assertIs(kwargs["http_client"], http_client.return_value)
        self.assertIs(
            http_client.call_args.kwargs["transport"],
            transport.return_value,
        )
        self.assertFalse(http_client.call_args.kwargs["follow_redirects"])
        self.assertFalse(http_client.call_args.kwargs["trust_env"])
        self.assertEqual(kwargs["max_retries"], 0)

    def test_custom_provider_is_available_through_normal_provider_contract(self):
        record = custom.create_custom_api_connection(self.payload())
        custom_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[custom_id] = "test-api-key"
        providers.SESSION_PROVIDER_VALIDATION[custom_id] = "verified"

        config = providers.provider_config(custom_id)
        self.assertEqual(config["name"], "Private Gateway")
        self.assertTrue(config["custom_api"])
        self.assertTrue(providers.provider_enabled(custom_id))
        self.assertEqual(providers.get_provider_model(custom_id), "vendor/model-a")

        models = providers.get_available_models(custom_id)
        self.assertEqual(
            [item["id"] for item in models],
            ["vendor/model-a", "model-b"],
        )
        self.assertEqual(models[0]["capabilities"]["tools"], True)
        self.assertEqual(models[0]["capabilities"]["image"], False)
        self.assertEqual(models[0]["source"], "user-configured")

    def test_disabled_custom_provider_cannot_dispatch_or_discover(self):
        record = custom.create_custom_api_connection(
            self.payload(enabled=False)
        )
        custom_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[custom_id] = "test-api-key"

        self.assertFalse(providers.provider_enabled(custom_id))
        self.assertEqual(providers.get_available_models(custom_id), [])
        with self.assertRaises(ValueError):
            providers.get_provider_client(custom_id)
        with self.assertRaises(ValueError):
            providers.get_provider_model(custom_id)

    def test_unconfigured_custom_provider_never_reads_an_environment_key(self):
        record = custom.create_custom_api_connection(self.payload())
        custom_id = record["id"]
        with patch.dict(os.environ, {"CUSTOM_API_KEY": "unrelated-secret"}):
            self.assertEqual(providers.provider_key(custom_id), "")
            status = providers.credential_status(custom_id)
        self.assertFalse(status["configured"])
        self.assertNotIn("unrelated-secret", str(status))

    def test_modelscope_is_first_class_and_discovers_account_models(self):
        config = providers.provider_config("modelscope")
        self.assertEqual(config["base_url"], "https://api-inference.modelscope.cn/v1")
        self.assertEqual(config["api_key"], "MODELSCOPE_API_KEY")
        self.assertEqual(config["default_model"], "Qwen/Qwen4-35B-A3B")
        self.assertEqual(config["catalog_type"], "available")
        self.assertTrue(config["show_in_provider_manager"])

        from types import SimpleNamespace
        page = SimpleNamespace(data=[
            SimpleNamespace(id="Qwen/Qwen4-35B-A3B"),
            SimpleNamespace(id="Qwen/bge-embedding-v1"),
        ])
        client = SimpleNamespace(models=SimpleNamespace(list=lambda: page))
        with patch.object(providers, "provider_enabled", return_value=True), patch.object(
            providers, "provider_key", return_value="modelscope-test-token"
        ), patch.object(providers, "get_provider_client", return_value=client):
            models = providers.get_available_models("modelscope", strict=True)
            discovered = providers.discover_free_models("modelscope")
        self.assertEqual([item["id"] for item in models], ["Qwen/Qwen4-35B-A3B"])
        self.assertTrue(models[0]["capabilities"]["image"])
        self.assertFalse(any(item.get("free_tier") for item in discovered))


class CustomAPICredentialValidationTests(unittest.TestCase):
    @patch("provider_credentials.ValidatedHTTPTransport")
    @patch("provider_credentials.httpx.Client")
    def test_custom_endpoint_uses_models_route_bearer_auth_and_no_redirects(
        self, client_factory, transport_factory
    ):
        client = client_factory.return_value.__enter__.return_value
        client.get.return_value = httpx.Response(
            200, json={"data": [{"id": "model-a"}]}
        )
        state = provider_credentials.validate_provider_key(
            "custom-test",
            "secret-test-key",
            custom_endpoint="https://api.example.com/v1",
        )
        self.assertEqual(state, "verified")
        self.assertIs(
            client_factory.call_args.kwargs["transport"],
            transport_factory.return_value,
        )
        self.assertFalse(client_factory.call_args.kwargs["follow_redirects"])
        self.assertFalse(client_factory.call_args.kwargs["trust_env"])
        args, kwargs = client.get.call_args
        self.assertEqual(args[0], "https://api.example.com/v1/models")
        self.assertEqual(
            kwargs["headers"]["Authorization"], "Bearer secret-test-key"
        )
        self.assertNotIn("secret-test-key", str(state))

    @patch("provider_credentials.ValidatedHTTPTransport")
    @patch("provider_credentials.httpx.Client")
    def test_custom_endpoint_rejects_authentication_failure(
        self, client_factory, _transport_factory
    ):
        client_factory.return_value.__enter__.return_value.get.return_value = (
            httpx.Response(401, json={"error": "denied"})
        )
        with self.assertRaises(provider_credentials.CredentialValidationError):
            provider_credentials.validate_provider_key(
                "custom-test", "secret-test-key",
                custom_endpoint="https://api.example.com/v1",
            )

    @patch("provider_credentials.ValidatedHTTPTransport")
    @patch("provider_credentials.httpx.Client")
    def test_custom_endpoint_rejects_malformed_catalog(
        self, client_factory, _transport_factory
    ):
        client = client_factory.return_value.__enter__.return_value
        for payload in ({}, {"data": [{"name": "missing-id"}]}, {"data": "not-a-list"}):
            client.get.return_value = httpx.Response(200, json=payload)
            with self.subTest(payload=payload):
                with self.assertRaises(provider_credentials.CredentialValidationError):
                    provider_credentials.validate_provider_key(
                        "custom-test", "secret-test-key",
                        custom_endpoint="https://api.example.com/v1",
                    )

    @patch("provider_credentials.ValidatedHTTPTransport")
    @patch("provider_credentials.httpx.Client")
    def test_custom_endpoint_redirect_is_not_followed(
        self, client_factory, _transport_factory
    ):
        client = client_factory.return_value.__enter__.return_value
        client.get.return_value = httpx.Response(
            302, headers={"Location": "https://127.0.0.1/internal"}
        )
        with self.assertRaises(provider_credentials.CredentialValidationError):
            provider_credentials.validate_provider_key(
                "custom-test",
                "secret-test-key",
                custom_endpoint="https://api.example.com/v1",
            )
        client_factory.assert_called_once()
        self.assertFalse(client_factory.call_args.kwargs["follow_redirects"])
        client.get.assert_called_once_with(
            "https://api.example.com/v1/models",
            headers={
                "Authorization": "Bearer secret-test-key",
                "Accept": "application/json",
            },
        )

    @patch("provider_credentials.httpx.get")
    def test_custom_endpoint_can_be_explicitly_saved_unverified(self, get):
        state = provider_credentials.validate_provider_key(
            "custom-test", "secret-test-key",
            allow_unverified=True,
            custom_endpoint="https://api.example.com/v1",
        )
        self.assertEqual(state, "unverified")
        get.assert_not_called()

    @patch("provider_credentials.httpx.get")
    def test_modelscope_credential_validation_uses_access_token(self, get):
        get.return_value = httpx.Response(200, json={"data": [{"id": "Qwen/Qwen4-35B-A3B"}]})
        state = provider_credentials.validate_provider_key("modelscope", "modelscope-test-token")
        self.assertEqual(state, "verified")
        args, kwargs = get.call_args
        self.assertEqual(args[0], "https://api-inference.modelscope.cn/v1/models")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer modelscope-test-token")
        self.assertFalse(kwargs["follow_redirects"])
        self.assertFalse(kwargs["trust_env"])


    def test_frontend_model_id_parser_executes_actual_form_submission(self):
        import subprocess
        root = Path(__file__).resolve().parents[1]
        script = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("static/app.js", "utf8");
const html = fs.readFileSync("static/index.html", "utf8");
const toolsCheckbox = html.match(/<input id="custom-api-tools" type="checkbox"([^>]*)>/);
assert.ok(toolsCheckbox, "the custom tool capability checkbox must exist");
assert.doesNotMatch(toolsCheckbox[1], /\bchecked\b/i, "tool calling must default to unchecked");

const parserMatch = source.match(
  /^function parseCustomAPIModelIDs\(value\) \{[\s\S]*?^\}/m
);
assert.ok(parserMatch, "the actual form parser must exist");

const submitMatch = source.match(
  /^customAPIForm\.addEventListener\("submit", async event => \{\n[\s\S]*?^\}\);/m
);
assert.ok(submitMatch, "the actual custom API submit handler must exist");

const inputs = {
  "save-custom-api": {disabled: false},
  "custom-api-model-ids": {
    value: "  org/lower-modeln-1.2:alpha  \r\norg/UPPER-MODELN-2.0:beta,\nvendor/model-v3.4:stable "
  },
  "custom-api-name": {value: "Test Gateway"},
  "custom-api-base-url": {value: "https://api.example.com/v1"},
  "custom-api-default-model": {value: "org/lower-modeln-1.2:alpha"},
  "custom-api-tools": {checked: false},
  "custom-api-image": {checked: false},
  "custom-api-enabled": {checked: true},
  "custom-api-key": {value: "test-key"},
  "custom-api-unverified": {checked: false}
};
const calls = [];
let submitHandler;
let prevented = false;
const sandbox = {
  document: {getElementById: id => inputs[id]},
  customAPIForm: {
    addEventListener: (type, handler) => {
      assert.equal(type, "submit");
      submitHandler = handler;
    }
  },
  customAPIId: {value: ""},
  customAPIStatus: {textContent: ""},
  customAPIRequest: async (path, method, payload) => {
    calls.push({path, method, payload});
    return {id: "custom-test-id", configured: false};
  },
  refreshProviderStatus: async () => {},
  loadCustomAPIConnections: async () => {},
  customAPIFormReset: () => {},
  catalogRequest: 0
};

vm.runInNewContext(parserMatch[0], sandbox);
vm.runInNewContext(submitMatch[0], sandbox);
assert.equal(typeof submitHandler, "function");

(async () => {
  await submitHandler({preventDefault: () => { prevented = true; }});
  assert.equal(prevented, true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].path, "");
  assert.equal(calls[0].method, "POST");
  assert.deepEqual(Array.from(calls[0].payload.model_ids), [
    "org/lower-modeln-1.2:alpha",
    "org/UPPER-MODELN-2.0:beta",
    "vendor/model-v3.4:stable"
  ]);
  assert.equal(
    calls[0].payload.default_model,
    "org/lower-modeln-1.2:alpha"
  );
  assert.ok(
    calls[0].payload.model_ids.includes(calls[0].payload.default_model),
    "the selected default model must remain a member of the parsed IDs"
  );
  assert.equal(calls[0].payload.supports_tools, false);
  assert.equal(calls[0].payload.supports_image, false);
  assert.equal(calls[0].payload.enabled, true);

  // Empty lines and delimiters are discarded by the parser; the backend's
  // existing model-list validator continues to reject an empty model set.
  const parse = sandbox.parseCustomAPIModelIDs;
  assert.deepEqual(Array.from(parse(" \r\n,  , ")), []);
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""
        subprocess.run(
            ["node", "-e", script],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        )


    def test_frontend_edit_and_save_preserve_explicit_capability_values(self):
        import subprocess
        root = Path(__file__).resolve().parents[1]
        script = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("static/app.js", "utf8");
const parserMatch = source.match(
  /^function parseCustomAPIModelIDs\(value\) \{[\s\S]*?^\}/m
);
const editMatch = source.match(
  /^function editCustomAPIConnection\(connection\) \{[\s\S]*?^\}/m
);
const submitMatch = source.match(
  /^customAPIForm\.addEventListener\("submit", async event => \{\n[\s\S]*?^\}\);/m
);
assert.ok(parserMatch, "the actual custom API model parser must exist");
assert.ok(editMatch, "the actual custom API edit handler must exist");
assert.ok(submitMatch, "the actual custom API submit handler must exist");

(async () => {
  for (const [supportsTools, supportsImage] of [[true, false], [false, true]]) {
    const inputs = {
      "custom-api-name": {value: ""},
      "custom-api-base-url": {value: ""},
      "custom-api-model-ids": {value: ""},
      "custom-api-default-model": {value: ""},
      "custom-api-tools": {checked: false},
      "custom-api-image": {checked: false},
      "custom-api-enabled": {checked: false},
      "custom-api-key": {value: "", required: true},
      "custom-api-key-label": {hidden: false},
      "custom-api-unverified-label": {hidden: false},
      "custom-api-form-heading": {textContent: ""},
      "save-custom-api": {textContent: "", disabled: false},
      "cancel-custom-api-edit": {hidden: true}
    };
    const calls = [];
    const sandbox = {
      document: {getElementById: id => inputs[id]},
      customAPIId: {value: ""},
      customAPIStatus: {textContent: ""},
      customAPIForm: {
        addEventListener: (_type, handler) => { sandbox.submitHandler = handler; },
        scrollIntoView: () => {}
      },
      customAPIRequest: async (path, method, payload) => {
        calls.push({path, method, payload});
        return {id: "custom-edit-id", configured: true};
      },
      refreshProviderStatus: async () => {},
      loadCustomAPIConnections: async () => {},
      customAPIFormReset: () => {},
      invalidateCustomAPIModelCache: () => {},
      catalogRequest: 0
    };
    vm.runInNewContext(parserMatch[0], sandbox);
    vm.runInNewContext(editMatch[0], sandbox);
    vm.runInNewContext(submitMatch[0], sandbox);
    sandbox.editCustomAPIConnection({
      id: "custom-edit-id", name: "Edit Gateway",
      base_url: "https://api.example.com/v1",
      model_ids: ["model-a"], default_model: "model-a",
      supports_tools: supportsTools, supports_image: supportsImage, enabled: true
    });
    assert.equal(inputs["custom-api-tools"].checked, supportsTools);
    assert.equal(inputs["custom-api-image"].checked, supportsImage);
    await sandbox.submitHandler({preventDefault: () => {}});
    assert.equal(calls.length, 1);
    assert.equal(calls[0].path, "/custom-edit-id");
    assert.equal(calls[0].method, "PUT");
    assert.equal(calls[0].payload.supports_tools, supportsTools);
    assert.equal(calls[0].payload.supports_image, supportsImage);
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""
        result = subprocess.run(
            ["node", "-e", script],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
