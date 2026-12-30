import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
import types

import httpx
from openai import OpenAI
from unittest.mock import patch

import custom_api_connections as custom
import providers


class CustomAPISDKBoundaryReproductionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = patch.object(
            custom, "CONFIG_PATH", Path(self.directory.name) / "custom.json"
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.keys = patch.dict(providers.SESSION_PROVIDER_KEYS, {}, clear=True)
        self.keys.start()
        self.addCleanup(self.keys.stop)
        self.validation = patch.dict(
            providers.SESSION_PROVIDER_VALIDATION, {}, clear=True
        )
        self.validation.start()
        self.addCleanup(self.validation.stop)
        saved = patch("providers.read_saved_credential", return_value=None)
        saved.start()
        self.addCleanup(saved.stop)
        self.record = custom.create_custom_api_connection({
            "name": "SDK Boundary Test",
            "base_url": "https://api.example.com/v1",
            "model_ids": ["model-a", "model-b"],
            "default_model": "model-a",
            "supports_tools": False,
            "supports_image": False,
            "enabled": True,
        })
        self.connection_id = self.record["id"]
        providers.SESSION_PROVIDER_KEYS[self.connection_id] = "boundary-test-secret"
        providers.SESSION_PROVIDER_VALIDATION[self.connection_id] = "verified"
        patch_client = patch.object(
            providers, "_custom_api_client_from_snapshot",
            return_value=SimpleNamespace(),
        )
        patch_client.start()
        self.addCleanup(patch_client.stop)

    def _snapshot(self):
        return providers.get_custom_api_execution_snapshot(
            self.connection_id, "model-a"
        )

    @staticmethod
    def _contains_identity(value, targets, seen=None, depth=0):
        if any(value is target for target in targets):
            return True
        if depth > 7 or value is None or isinstance(
            value, (str, bytes, int, float, bool, type)
        ):
            return False
        seen = seen if seen is not None else set()
        marker = id(value)
        if marker in seen:
            return False
        seen.add(marker)
        if isinstance(value, dict):
            children = list(value.keys()) + list(value.values())
        elif isinstance(value, (tuple, list, set, frozenset)):
            children = list(value)
        elif isinstance(value, types.MethodType):
            children = [value.__self__, value.__func__]
        elif isinstance(value, types.FunctionType):
            children = [cell.cell_contents for cell in (value.__closure__ or ())]
        else:
            try:
                children = list(vars(value).values())
            except (TypeError, AttributeError):
                children = []
            for cls in type(value).__mro__:
                slots = getattr(cls, "__slots__", ())
                if isinstance(slots, str):
                    slots = (slots,)
                for name in slots:
                    try:
                        children.append(object.__getattribute__(value, name))
                    except (AttributeError, TypeError):
                        pass
        return any(
            CustomAPISDKBoundaryReproductionTests._contains_identity(
                child, targets, seen, depth + 1
            )
            for child in children
        )

    def test_f01_sanitized_error_traceback_does_not_retain_sdk_state(self):
        request = httpx.Request(
            "POST", "https://api.example.com/v1/chat/completions",
            headers={"authorization": "Bearer boundary-test-secret"},
        )
        response = httpx.Response(401, request=request)

        class SDKFailure(RuntimeError):
            def __init__(inner_self):
                inner_self.status_code = 401
                inner_self.request = request
                inner_self.response = response

        failure = SDKFailure()

        class Completions:
            def create(inner_self, **_arguments):
                raise failure

        client = SimpleNamespace(
            chat=SimpleNamespace(completions=Completions()),
            with_options=lambda **_options: client,
        )
        snapshot = self._snapshot()
        object.__setattr__(snapshot, "client", client)
        guarded = providers.guard_custom_api_client(snapshot)

        with self.assertRaises(providers.CustomAPIRequestError) as raised:
            guarded.chat.completions.create(model="model-a", messages=[])

        self.assertEqual(raised.exception.status_code, 401)
        sensitive = (snapshot, client, request, response, failure, snapshot.credential)
        traceback = raised.exception.__traceback__
        provider_frames = []
        while traceback is not None:
            frame = traceback.tb_frame
            if frame.f_globals.get("__name__") == "providers":
                provider_frames.append(frame)
            traceback = traceback.tb_next
        self.assertTrue(provider_frames)
        for frame in provider_frames:
            for local_value in frame.f_locals.values():
                self.assertFalse(
                    self._contains_identity(local_value, sensitive),
                    f"provider traceback frame {frame.f_code.co_name} retains SDK state",
                )

    def test_f02_dispatch_rejects_model_other_than_snapshot_selection(self):
        calls = []

        class Completions:
            def create(inner_self, **arguments):
                calls.append(arguments)
                return {"ok": True}

        snapshot = self._snapshot()
        object.__setattr__(snapshot, "client", SimpleNamespace(
            chat=SimpleNamespace(completions=Completions()),
            with_options=lambda **_options: client,
        ))
        client = snapshot.client
        guarded = providers.guard_custom_api_client(snapshot)

        with self.assertRaises(PermissionError):
            guarded.chat.completions.create(model="model-b", messages=[])

        self.assertEqual(calls, [])

    def test_f03_unsupported_file_operation_is_rejected_before_http_dispatch(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(200, content=b"file-content")

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        self.addCleanup(http_client.close)
        with patch.object(
            providers,
            "_custom_api_client_from_snapshot",
            side_effect=lambda endpoint, credential: OpenAI(
                api_key=credential,
                base_url=endpoint,
                http_client=http_client,
                timeout=10,
                max_retries=0,
            ),
        ):
            snapshot = self._snapshot()

        guarded = providers.guard_custom_api_client(snapshot)
        with self.assertRaises(AttributeError):
            guarded.files.content("file_123")

        self.assertEqual(
            requests, [],
            "an unsupported SDK resource dispatched an authenticated HTTP request",
        )


if __name__ == "__main__":
    unittest.main()
