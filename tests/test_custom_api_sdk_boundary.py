import asyncio
import gc
import json
import tempfile
from functools import partial
import unittest
import weakref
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

    def _assert_clean_sdk_traceback(self, exception, sensitive):
        self.assertIsNone(exception.__cause__)
        self.assertIsNone(exception.__context__)
        frames = []
        traceback = exception.__traceback__
        while traceback is not None:
            frames.append(traceback.tb_frame)
            traceback = traceback.tb_next
        self.assertTrue(frames, "the retained exception must have a traceback")
        for frame in frames:
            self.assertFalse(
                self._contains_identity(frame.f_locals, sensitive),
                f"traceback frame {frame.f_code.co_filename}:{frame.f_code.co_name} retains SDK state",
            )

    @staticmethod
    def _capture_exception(operation, expected_type):
        """Capture a live traceback without retaining the test fixture in this frame."""
        holder = []
        try:
            operation()
        except expected_type as error:
            holder.append(error)
        finally:
            operation = None
        if not holder:
            raise AssertionError(
                f"Expected {expected_type.__name__} was not raised."
            )
        return holder.pop()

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

        raised = self._capture_exception(
            partial(guarded.chat.completions.create, model="model-a", messages=[]),
            providers.CustomAPIRequestError,
        )

        self.assertEqual(raised.status_code, 401)
        sensitive = (snapshot, client, request, response, failure, snapshot.credential)
        self._assert_clean_sdk_traceback(raised, sensitive)

    def test_f01_raw_response_parse_failure_does_not_retain_response_or_transport(self):
        request = httpx.Request(
            "POST", "https://api.example.com/v1/chat/completions",
            headers={"authorization": "Bearer boundary-test-secret"},
        )
        response = httpx.Response(500, request=request)

        class SDKFailure(RuntimeError):
            status_code = 500
            def __init__(inner_self):
                inner_self.request = request
                inner_self.response = response

        failure = SDKFailure()

        class FakeRawResponse:
            def parse(inner_self):
                raise failure

            def close(inner_self):
                return None

        FakeRawResponse.__module__ = "openai._legacy_response"
        FakeRawResponse.__name__ = "LegacyAPIResponse"
        raw = FakeRawResponse()
        snapshot = self._snapshot()
        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(
                with_raw_response=SimpleNamespace(
                    create=lambda **_kwargs: raw
                )
            )),
            with_options=lambda **_options: client,
        )
        object.__setattr__(snapshot, "client", client)
        guarded = providers.guard_custom_api_client(snapshot)
        wrapped = guarded.chat.completions.with_raw_response.create(
            model="model-a", messages=[]
        )

        raised = self._capture_exception(
            partial(wrapped.parse), providers.CustomAPIRequestError
        )

        self.assertEqual(raised.status_code, 500)
        self._assert_clean_sdk_traceback(
            raised,
            (snapshot, client, raw, request, response, failure, snapshot.credential),
        )

    def test_f01_deferred_streaming_context_enter_and_exit_failures_are_clean(self):
        request = httpx.Request(
            "POST", "https://api.example.com/v1/chat/completions",
            headers={"authorization": "Bearer boundary-test-secret"},
        )
        response = httpx.Response(503, request=request)

        class SDKFailure(RuntimeError):
            status_code = 503
            def __init__(inner_self):
                inner_self.request = request
                inner_self.response = response

        enter_failure = SDKFailure()
        exit_failure = SDKFailure()

        class FakeResponseContext:
            def __init__(inner_self, *, fail_enter=False, fail_exit=False):
                inner_self.fail_enter = fail_enter
                inner_self.fail_exit = fail_exit

            def __enter__(inner_self):
                if inner_self.fail_enter:
                    raise enter_failure
                return inner_self

            def __exit__(inner_self, *_exc_info):
                if inner_self.fail_exit:
                    raise exit_failure
                return False

            def close(inner_self):
                return None

        FakeResponseContext.__module__ = "openai._response"
        FakeResponseContext.__name__ = "ResponseContextManager"
        snapshot = self._snapshot()
        contexts = []

        def create_context(fail_enter=False, fail_exit=False):
            context = FakeResponseContext(
                fail_enter=fail_enter, fail_exit=fail_exit
            )
            contexts.append(context)
            return context

        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(
                with_streaming_response=SimpleNamespace(
                    create=lambda **kwargs: create_context(
                        fail_enter=kwargs.get("fail_enter", False),
                        fail_exit=kwargs.get("fail_exit", False),
                    )
                )
            )),
            with_options=lambda **_options: client,
        )
        object.__setattr__(snapshot, "client", client)
        guarded = providers.guard_custom_api_client(snapshot)

        enter_wrapper = guarded.chat.completions.with_streaming_response.create(
            model="model-a", fail_enter=True
        )
        enter_raised = self._capture_exception(
            partial(enter_wrapper.__enter__), providers.CustomAPIRequestError
        )
        self.assertEqual(enter_raised.status_code, 503)
        self._assert_clean_sdk_traceback(
            enter_raised,
            (snapshot, client, contexts[0], request, response,
             enter_failure, snapshot.credential),
        )

        exit_wrapper = guarded.chat.completions.with_streaming_response.create(
            model="model-a", fail_exit=True
        )
        self.assertIs(exit_wrapper.__enter__(), exit_wrapper)
        propagated_failure = RuntimeError("upstream application exception")
        propagated_failure.request = request
        propagated_failure.response = response
        exit_result = exit_wrapper.__exit__(
            RuntimeError,
            propagated_failure,
            propagated_failure.__traceback__,
        )
        self.assertFalse(exit_result)
        self.assertIsNone(object.__getattribute__(
            exit_wrapper, "_AuthorizedStreamingResult__resource"
        ))
        self.assertIsNone(object.__getattribute__(
            exit_wrapper, "_AuthorizedStreamingResult__context_manager"
        ))
        self.assertIsNone(object.__getattribute__(
            exit_wrapper, "_AuthorizedStreamingResult__lease"
        ))

    def test_f01_stream_iteration_and_close_failures_do_not_retain_sdk_state(self):
        request = httpx.Request(
            "POST", "https://api.example.com/v1/chat/completions",
            headers={"authorization": "Bearer boundary-test-secret"},
        )
        response = httpx.Response(502, request=request)

        class SDKFailure(RuntimeError):
            def __init__(inner_self, status_code):
                inner_self.status_code = status_code
                inner_self.request = request
                inner_self.response = response

        iteration_failure = SDKFailure(502)
        close_failure = SDKFailure(504)

        class FailingStream:
            def __iter__(inner_self):
                raise iteration_failure

            def close(inner_self):
                raise close_failure

        FailingStream.__module__ = "openai._streaming"
        FailingStream.__name__ = "Stream"

        class CloseFailingStream:
            def __iter__(inner_self):
                return iter(())

            def close(inner_self):
                raise close_failure

        CloseFailingStream.__module__ = "openai._streaming"
        CloseFailingStream.__name__ = "Stream"
        snapshot = self._snapshot()
        streams = []

        def make_stream(close_only=False):
            value = CloseFailingStream() if close_only else FailingStream()
            streams.append(value)
            return value

        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(
                create=lambda **kwargs: make_stream(
                    close_only=kwargs.get("close_only", False)
                )
            )),
            with_options=lambda **_options: client,
        )
        object.__setattr__(snapshot, "client", client)
        guarded = providers.guard_custom_api_client(snapshot)

        iteration_stream = guarded.chat.completions.create(
            model="model-a", stream=True
        )
        iteration_raised = self._capture_exception(
            partial(list, iteration_stream), providers.CustomAPIRequestError
        )
        self.assertEqual(iteration_raised.status_code, 502)
        self._assert_clean_sdk_traceback(
            iteration_raised,
            (snapshot, client, streams[0], request, response,
             iteration_failure, close_failure, snapshot.credential),
        )

        close_stream = guarded.chat.completions.create(
            model="model-a", stream=True, close_only=True
        )
        close_raised = self._capture_exception(
            partial(list, close_stream), providers.CustomAPIRequestError
        )
        self.assertEqual(close_raised.status_code, 504)
        self._assert_clean_sdk_traceback(
            close_raised,
            (snapshot, client, streams[1], request, response,
             close_failure, snapshot.credential),
        )

    def test_f01_stale_snapshot_authorization_failure_has_no_retained_snapshot(self):
        calls = []
        snapshot = self._snapshot()

        class Completions:
            def create(inner_self, **kwargs):
                calls.append(kwargs)
                return {"ok": True}

        client = SimpleNamespace(
            chat=SimpleNamespace(completions=Completions()),
            with_options=lambda **_options: client,
        )
        object.__setattr__(snapshot, "client", client)
        guarded = providers.guard_custom_api_client(snapshot)
        custom.update_custom_api_connection(
            self.connection_id,
            {
                "name": "Mutated snapshot",
                "base_url": "https://api.example.com/v1",
                "model_ids": ["model-a", "model-b"],
                "default_model": "model-a",
                "supports_tools": False,
                "supports_image": False,
                "enabled": True,
            },
        )

        raised = self._capture_exception(
            partial(guarded.chat.completions.create, model="model-a", messages=[]),
            providers.StaleProviderExecutionSnapshot,
        )

        self.assertEqual(calls, [])
        self._assert_clean_sdk_traceback(
            raised, (snapshot, client, snapshot.credential)
        )

    def test_f01_unsupported_sdk_response_is_rejected_without_retaining_result(self):
        class UnsupportedSDKResult:
            pass

        unsupported = UnsupportedSDKResult()
        snapshot = self._snapshot()
        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(
                create=lambda **_kwargs: unsupported
            )),
            with_options=lambda **_options: client,
        )
        object.__setattr__(snapshot, "client", client)
        guarded = providers.guard_custom_api_client(snapshot)

        raised = self._capture_exception(
            partial(guarded.chat.completions.create, model="model-a", messages=[]),
            providers.UnsupportedCustomAPIResponseError,
        )

        self._assert_clean_sdk_traceback(
            raised, (snapshot, client, unsupported, snapshot.credential)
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

    def test_f02_model_is_pinned_for_normal_raw_streaming_and_derived_clients(self):
        calls = []

        class FakeResponse:
            def parse(inner_self):
                return {"ok": True}

            def close(inner_self):
                return None

        FakeResponse.__module__ = "openai._legacy_response"
        FakeResponse.__name__ = "LegacyAPIResponse"

        class Completions:
            def create(inner_self, model=None, **arguments):
                calls.append((model, arguments))
                return FakeResponse()

        snapshot = self._snapshot()
        completions = Completions()
        raw = SimpleNamespace(create=completions.create)
        stream = SimpleNamespace(create=completions.create)
        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(
                create=completions.create,
                with_raw_response=raw,
                with_streaming_response=stream,
            )),
            with_options=lambda **_options: client,
        )
        object.__setattr__(snapshot, "client", client)
        guarded = providers.guard_custom_api_client(snapshot)
        derived = guarded.with_options(timeout=5, max_retries=0)

        operations = (
            guarded.chat.completions.create,
            guarded.chat.completions.with_raw_response.create,
            guarded.chat.completions.with_streaming_response.create,
            derived.chat.completions.create,
            derived.chat.completions.with_raw_response.create,
            derived.chat.completions.with_streaming_response.create,
        )
        for operation in operations:
            with self.subTest(operation=operation):
                with self.assertRaises(PermissionError):
                    operation(model="model-b", messages=[])
                with self.assertRaises(PermissionError):
                    operation(model="model-not-configured", messages=[])
                with self.assertRaises(PermissionError):
                    operation(messages=[])

        with self.assertRaises(PermissionError):
            guarded.chat.completions.create("model-b", messages=[])

        self.assertEqual(calls, [])

    def test_f02_exact_builtin_model_validation_precedes_authorization_for_all_dispatch_modes(self):
        calls = []

        class EvilEq(str):
            def __eq__(self, other):
                raise AssertionError("attacker-controlled __eq__ executed")

            __hash__ = str.__hash__

        class EvilNe(str):
            def __ne__(self, other):
                raise AssertionError("attacker-controlled __ne__ executed")

            __hash__ = str.__hash__

        class EvilBoth(str):
            def __eq__(self, other):
                raise AssertionError("attacker-controlled __eq__ executed")

            def __ne__(self, other):
                raise AssertionError("attacker-controlled __ne__ executed")

            __hash__ = str.__hash__

        class Completions:
            def create(inner_self, model=None, **arguments):
                calls.append(model)
                return {"ok": True}

        create = Completions().create
        client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=create,
                    with_raw_response=SimpleNamespace(create=create),
                    with_streaming_response=SimpleNamespace(create=create),
                )
            ),
            with_options=lambda **_options: client,
        )
        snapshot = self._snapshot()
        object.__setattr__(snapshot, "client", client)
        guarded = providers.guard_custom_api_client(snapshot)
        derived_clients = (
            guarded.with_options(timeout=5),
            guarded.with_options(max_retries=0),
            guarded.with_options(timeout=5, max_retries=0),
        )
        operations = [
            guarded.chat.completions.create,
            guarded.chat.completions.with_raw_response.create,
            guarded.chat.completions.with_streaming_response.create,
        ]
        for derived in derived_clients:
            operations.extend((
                derived.chat.completions.create,
                derived.chat.completions.with_raw_response.create,
                derived.chat.completions.with_streaming_response.create,
            ))

        invalid_values = (
            "model-b", "model-not-configured", "", None, 7, object(),
            EvilEq("model-a"), EvilNe("model-a"), EvilBoth("model-a"),
        )
        with patch.object(
            providers, "custom_api_execution_lease",
            side_effect=AssertionError("authorization/lease admission occurred before model rejection"),
        ) as authorize:
            for operation in operations:
                for value in invalid_values:
                    with self.subTest(operation=operation, value_type=type(value).__name__):
                        with self.assertRaises(providers.CustomAPIModelScopeError):
                            operation(model=value, messages=[])
                with self.assertRaises(providers.CustomAPIModelScopeError):
                    operation(messages=[])
            with self.assertRaises(providers.CustomAPIModelScopeError):
                guarded.chat.completions.create("model-b", messages=[])
            authorize.assert_not_called()

        self.assertEqual(calls, [])
        self.assertEqual(
            guarded.chat.completions.create(model="model-a", messages=[]),
            {"ok": True},
        )
        self.assertEqual(calls, ["model-a"])

    def test_f02_unavailable_snapshot_model_is_rejected_before_authorization(self):
        snapshot = providers.get_custom_api_execution_snapshot(
            self.connection_id, "model-not-configured"
        )
        self.assertIs(snapshot.available, False)
        calls = []

        class Completions:
            def create(inner_self, **kwargs):
                calls.append(kwargs)
                return {"ok": True}

        object.__setattr__(snapshot, "client", SimpleNamespace(
            chat=SimpleNamespace(completions=Completions()),
            with_options=lambda **_options: None,
        ))
        guarded = providers.guard_custom_api_client(snapshot)
        with patch.object(
            providers, "custom_api_execution_lease",
            side_effect=AssertionError("unavailable model reached authorization"),
        ) as authorize:
            with self.assertRaises(providers.CustomAPIModelScopeError):
                guarded.chat.completions.create(
                    model="model-not-configured", messages=[]
                )
            authorize.assert_not_called()
        self.assertEqual(calls, [])

    def test_f02_hostile_model_values_never_reach_mock_http_transport(self):
        requests = []
        payload = {
            "id": "chatcmpl-pinned-model",
            "object": "chat.completion",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": "allowed"},
                "finish_reason": "stop",
            }],
        }

        def respond(request):
            requests.append(request)
            return httpx.Response(200, json=payload)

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
        derived_clients = (
            guarded.with_options(timeout=5),
            guarded.with_options(max_retries=0),
            guarded.with_options(timeout=5, max_retries=0),
        )
        operations = [
            guarded.chat.completions.create,
            guarded.chat.completions.with_raw_response.create,
            guarded.chat.completions.with_streaming_response.create,
        ]
        for derived in derived_clients:
            operations.extend((
                derived.chat.completions.create,
                derived.chat.completions.with_raw_response.create,
                derived.chat.completions.with_streaming_response.create,
            ))

        class EvilModel(str):
            def __eq__(self, other):
                raise AssertionError("hostile equality must never run")

            def __ne__(self, other):
                raise AssertionError("hostile inequality must never run")

            __hash__ = str.__hash__

        with patch.object(
            providers, "custom_api_execution_lease",
            side_effect=AssertionError("invalid model reached lease admission"),
        ):
            for operation in operations:
                for invalid in (EvilModel("attacker-model"), "model-b", "", 17, object()):
                    with self.assertRaises(providers.CustomAPIModelScopeError):
                        operation(model=invalid, messages=[])
                with self.assertRaises(providers.CustomAPIModelScopeError):
                    operation(messages=[])
        self.assertEqual(requests, [])

        result = guarded.chat.completions.create(
            model="model-a", messages=[{"role": "user", "content": "test"}]
        )
        self.assertEqual(result.choices[0].message.content, "allowed")
        self.assertEqual(len(requests), 1)
        self.assertEqual(json.loads(requests[0].content)["model"], "model-a")


    def test_f01_retained_parse_callable_does_not_retain_closed_sdk_response(self):
        class FakeAPIResponse:
            def parse(inner_self):
                return {"detached": True}

            def close(inner_self):
                inner_self.closed = True

        FakeAPIResponse.__module__ = "openai._response"
        FakeAPIResponse.__name__ = "APIResponse"

        class FakeResponseContext:
            def __init__(inner_self, response):
                inner_self.response = response

            def __enter__(inner_self):
                return inner_self.response

            def __exit__(inner_self, *_exc_info):
                inner_self.response.close()
                return False

        FakeResponseContext.__module__ = "openai._response"
        FakeResponseContext.__name__ = "ResponseContextManager"

        def create_facade():
            response = FakeAPIResponse()
            manager = FakeResponseContext(response)
            response_ref = weakref.ref(response)
            manager_ref = weakref.ref(manager)

            class Completions:
                def create(inner_self, **_kwargs):
                    return manager

            client = SimpleNamespace(
                chat=SimpleNamespace(completions=SimpleNamespace(
                    with_streaming_response=SimpleNamespace(
                        create=Completions().create
                    )
                )),
                with_options=lambda **_options: client,
            )
            snapshot = self._snapshot()
            object.__setattr__(snapshot, "client", client)
            guarded = providers.guard_custom_api_client(snapshot)
            facade = guarded.chat.completions.with_streaming_response.create(
                model="model-a", messages=[]
            )
            parser = facade.parse
            with facade:
                parsed = parser()
            return parser, response_ref, manager_ref, parsed

        parser, response_ref, manager_ref, parsed = create_facade()
        self.assertEqual(parsed, {"detached": True})
        gc.collect()
        self.assertIsNone(response_ref())
        self.assertIsNone(manager_ref())
        with self.assertRaises(RuntimeError):
            parser()

    def test_f01_parent_context_invalidates_and_detaches_borrowed_parsed_stream(self):
        references = {}

        class FakeStream:
            def __init__(inner_self, response, client):
                inner_self.response = response
                inner_self.client = client
                references["stream"] = weakref.ref(inner_self)

            def __iter__(inner_self):
                yield "chunk"

            def close(inner_self):
                inner_self.response = None
                inner_self.client = None

        FakeStream.__module__ = "openai._streaming"
        FakeStream.__name__ = "Stream"

        class FakeAPIResponse:
            def __init__(inner_self, client):
                inner_self.client = client
                references["response"] = weakref.ref(inner_self)

            def parse(inner_self):
                return FakeStream(inner_self, inner_self.client)

            def close(inner_self):
                return None

        FakeAPIResponse.__module__ = "openai._response"
        FakeAPIResponse.__name__ = "APIResponse"

        class FakeResponseContext:
            def __init__(inner_self, response):
                inner_self.response = response
                references["manager"] = weakref.ref(inner_self)

            def __enter__(inner_self):
                return inner_self.response

            def __exit__(inner_self, *_exc_info):
                response = inner_self.response
                inner_self.response = None
                response.close()
                return False

        FakeResponseContext.__module__ = "openai._response"
        FakeResponseContext.__name__ = "ResponseContextManager"

        def create_borrowed_stream():
            class FakeSDKClient:
                pass

            sdk_client = FakeSDKClient()
            references["client"] = weakref.ref(sdk_client)
            response = FakeAPIResponse(sdk_client)
            manager = FakeResponseContext(response)

            class Completions:
                def __init__(inner_self, context):
                    inner_self.context = context

                def create(inner_self, **_kwargs):
                    context = inner_self.context
                    inner_self.context = None
                    return context

            completions = Completions(manager)
            root_client = SimpleNamespace(
                chat=SimpleNamespace(completions=SimpleNamespace(
                    with_streaming_response=SimpleNamespace(
                        create=completions.create
                    )
                )),
                with_options=lambda **_options: root_client,
            )
            snapshot = self._snapshot()
            object.__setattr__(snapshot, "client", root_client)
            guarded = providers.guard_custom_api_client(snapshot)
            facade = guarded.chat.completions.with_streaming_response.create(
                model="model-a", messages=[]
            )
            with facade as response_facade:
                child = response_facade.parse()
            return child

        child = create_borrowed_stream()
        self.assertIsNone(object.__getattribute__(
            child, "_AuthorizedStreamingResult__resource"
        ))
        self.assertIsNone(object.__getattribute__(
            child, "_AuthorizedStreamingResult__context_manager"
        ))
        gc.collect()
        for key in ("stream", "response", "manager", "client"):
            self.assertIsNone(references[key](), key)
        with self.assertRaisesRegex(RuntimeError, "context has ended"):
            list(child)

    def test_f01_failed_context_entry_detaches_deferred_manager(self):
        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class FailedResponseContext:
            def __enter__(inner_self):
                raise RuntimeError("sensitive enter failure")

            def __exit__(inner_self, *_exc_info):
                return False

        FailedResponseContext.__module__ = "openai._response"
        FailedResponseContext.__name__ = "ResponseContextManager"

        def create_failed_facade():
            manager = FailedResponseContext()
            manager_ref = weakref.ref(manager)
            lease = CountingLease()

            class Completions:
                def __init__(inner_self, response):
                    inner_self.response = response

                def create(inner_self, **_kwargs):
                    response = inner_self.response
                    inner_self.response = None
                    return response

            completions = Completions(manager)
            client = SimpleNamespace(
                chat=SimpleNamespace(completions=SimpleNamespace(
                    with_streaming_response=SimpleNamespace(
                        create=completions.create
                    )
                )),
                with_options=lambda **_options: client,
            )
            snapshot = self._snapshot()
            object.__setattr__(snapshot, "client", client)
            with patch.object(providers, "custom_api_execution_lease", return_value=lease):
                facade = providers.guard_custom_api_client(
                    snapshot
                ).chat.completions.with_streaming_response.create(
                    model="model-a", messages=[]
                )
            manager = None
            raised = self._capture_exception(
                partial(facade.__enter__), providers.CustomAPIRequestError
            )
            return facade, manager_ref, lease, raised

        facade, manager_ref, lease, raised = create_failed_facade()
        self.assertEqual(raised.sdk_error_type, "RuntimeError")
        raised = None
        gc.collect()
        self.assertIsNone(manager_ref())
        self.assertEqual(lease.exits, 1)
        facade.close()
        self.assertEqual(lease.exits, 1)

    def test_f01_failed_async_context_entry_detaches_manager(self):
        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class FailedAsyncResponseContext:
            async def __aenter__(inner_self):
                raise RuntimeError("sensitive async enter failure")

            async def aclose(inner_self):
                inner_self.closed = True

        async def exercise():
            manager = FailedAsyncResponseContext()
            manager_ref = weakref.ref(manager)
            lease = CountingLease()
            lease.__enter__()
            facade = providers._AuthorizedStreamingResult(
                manager, lease, context_managed=True
            )
            manager = None
            with self.assertRaises(providers.CustomAPIRequestError):
                await facade.__aenter__()
            gc.collect()
            self.assertIsNone(manager_ref())
            self.assertEqual(lease.exits, 1)

        asyncio.run(exercise())

    def test_f01_close_failure_detaches_stream_and_releases_lease_once(self):
        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class SDKCloseFailure(RuntimeError):
            status_code = 502

        class FailingStream:
            def close(inner_self):
                raise SDKCloseFailure("sensitive")

        FailingStream.__module__ = "openai._streaming"
        FailingStream.__name__ = "Stream"

        lease = CountingLease()
        lease.__enter__()
        stream = FailingStream()
        stream_ref = weakref.ref(stream)
        facade = providers._AuthorizedStreamingResult(stream, lease)
        stream = None
        raised = self._capture_exception(
            partial(facade.close), providers.CustomAPIRequestError
        )
        self.assertEqual(raised.status_code, 502)
        gc.collect()
        self.assertIsNone(stream_ref())
        self.assertEqual(lease.exits, 1)
        facade.close()
        self.assertEqual(lease.exits, 1)

    def test_f01_async_stream_exhaustion_and_cancellation_detach_sdk_resources(self):
        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                inner_self.exits += 0
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class FakeAsyncStream:
            def __init__(inner_self):
                inner_self.values = iter(("one", "two"))

            def __aiter__(inner_self):
                return inner_self

            async def __anext__(inner_self):
                try:
                    return next(inner_self.values)
                except StopIteration:
                    raise StopAsyncIteration

            async def aclose(inner_self):
                if getattr(inner_self, "fail_close", False):
                    raise RuntimeError("sensitive async close failure")
                inner_self.closed = True

        FakeAsyncStream.__module__ = "openai._streaming"
        FakeAsyncStream.__name__ = "AsyncStream"

        class CancelledAsyncStream:
            def __aiter__(inner_self):
                return inner_self

            async def __anext__(inner_self):
                raise asyncio.CancelledError()

            async def aclose(inner_self):
                inner_self.closed = True

        CancelledAsyncStream.__module__ = "openai._streaming"
        CancelledAsyncStream.__name__ = "AsyncStream"

        async def exercise():
            lease = CountingLease()
            lease.__enter__()
            resource = FakeAsyncStream()
            resource_ref = weakref.ref(resource)
            facade = providers._AuthorizedStreamingResult(resource, lease)
            resource = None
            values = [item async for item in facade]
            gc.collect()
            self.assertEqual(values, ["one", "two"])
            self.assertIsNone(resource_ref())
            self.assertEqual(lease.exits, 1)
            await facade.aclose()
            self.assertEqual(lease.exits, 1)

            cancel_lease = CountingLease()
            cancel_lease.__enter__()
            cancelled = CancelledAsyncStream()
            cancelled_ref = weakref.ref(cancelled)
            cancel_facade = providers._AuthorizedStreamingResult(
                cancelled, cancel_lease
            )
            cancelled = None
            iterator = cancel_facade.__aiter__()
            with self.assertRaises(asyncio.CancelledError):
                await iterator.__anext__()
            gc.collect()
            self.assertIsNone(cancelled_ref())
            self.assertEqual(cancel_lease.exits, 1)

            unsupported_lease = CountingLease()
            unsupported_lease.__enter__()
            unsupported_resource = FakeAsyncStream()
            unsupported_ref = weakref.ref(unsupported_resource)
            unsupported_resource.values = iter((object(),))
            unsupported_facade = providers._AuthorizedStreamingResult(
                unsupported_resource, unsupported_lease
            )
            unsupported_resource = None
            with self.assertRaises(providers.UnsupportedCustomAPIResponseError):
                _ = [item async for item in unsupported_facade]
            gc.collect()
            self.assertIsNone(unsupported_ref())
            self.assertEqual(unsupported_lease.exits, 1)

            iteration_lease = CountingLease()
            iteration_lease.__enter__()
            iteration_resource = FakeAsyncStream()
            iteration_ref = weakref.ref(iteration_resource)
            iteration_resource.values = (1 // 0 for _ in (0,))
            iteration_facade = providers._AuthorizedStreamingResult(
                iteration_resource, iteration_lease
            )
            iteration_resource = None
            with self.assertRaises(providers.CustomAPIRequestError):
                _ = [item async for item in iteration_facade]
            gc.collect()
            self.assertIsNone(iteration_ref())
            self.assertEqual(iteration_lease.exits, 1)

            close_lease = CountingLease()
            close_lease.__enter__()
            close_resource = FakeAsyncStream()
            close_resource.fail_close = True
            close_ref = weakref.ref(close_resource)
            close_facade = providers._AuthorizedStreamingResult(
                close_resource, close_lease
            )
            close_resource = None
            with self.assertRaises(providers.CustomAPIRequestError):
                await close_facade.aclose()
            gc.collect()
            self.assertIsNone(close_ref())
            self.assertEqual(close_lease.exits, 1)

        asyncio.run(exercise())

    def test_f01_real_sdk_streaming_context_detaches_response_and_parse_callable(self):
        from openai._response import ResponseContextManager

        requests = []
        payload = {
            "id": "chatcmpl-streaming-response",
            "object": "chat.completion",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": "parsed"},
                "finish_reason": "stop",
            }],
        }

        def respond(request):
            requests.append(request)
            return httpx.Response(200, json=payload)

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
        refs = {"manager": None, "response": None}
        original_enter = ResponseContextManager.__enter__

        def capture_enter(manager):
            response = original_enter(manager)
            refs["manager"] = weakref.ref(manager)
            refs["response"] = weakref.ref(response)
            return response

        with patch.object(ResponseContextManager, "__enter__", capture_enter):
            facade = guarded.chat.completions.with_streaming_response.create(
                model="model-a",
                messages=[{"role": "user", "content": "test"}],
            )
            parser = facade.parse
            with facade:
                parsed = parser()
        self.assertEqual(parsed.choices[0].message.content, "parsed")
        self.assertEqual(len(requests), 1)
        gc.collect()
        self.assertIsNone(refs["manager"]())
        self.assertIsNone(refs["response"]())
        with self.assertRaises(RuntimeError):
            parser()


    def test_f02_keyword_model_survives_sdk_compatible_kwargs_callback(self):
        calls = []

        class Completions:
            def create(inner_self, **arguments):
                calls.append(arguments)
                return {"ok": True}

        client = SimpleNamespace(
            chat=SimpleNamespace(completions=Completions()),
            with_options=lambda **_options: client,
        )
        snapshot = self._snapshot()
        object.__setattr__(snapshot, "client", client)
        guarded = providers.guard_custom_api_client(snapshot)

        result = guarded.chat.completions.create(
            model="model-a", messages=[]
        )

        self.assertEqual(result, {"ok": True})
        self.assertEqual(calls, [{"model": "model-a", "messages": []}])

    def test_f02_positional_model_is_bound_from_sdk_signature(self):
        calls = []

        class Completions:
            def create(inner_self, model, **arguments):
                calls.append((model, arguments))
                return {"ok": True}

        client = SimpleNamespace(
            chat=SimpleNamespace(completions=Completions()),
            with_options=lambda **_options: client,
        )
        snapshot = self._snapshot()
        object.__setattr__(snapshot, "client", client)
        guarded = providers.guard_custom_api_client(snapshot)

        result = guarded.chat.completions.create("model-a", messages=[])

        self.assertEqual(result, {"ok": True})
        self.assertEqual(calls, [("model-a", {"messages": []})])


    def test_f01_successful_async_context_entry_returns_protected_facade(self):
        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class AsyncResponseContext:
            async def __aenter__(inner_self):
                return inner_self

            async def __aexit__(inner_self, *_exc_info):
                if getattr(inner_self, "fail_exit", False):
                    raise RuntimeError("sensitive async context-exit failure")
                return False

            async def aclose(inner_self):
                inner_self.closed = True

        async def exercise():
            lease = CountingLease()
            lease.__enter__()
            manager = AsyncResponseContext()
            facade = providers._AuthorizedStreamingResult(
                manager, lease, context_managed=True
            )
            entered = await facade.__aenter__()
            self.assertIs(entered, facade)
            await facade.__aexit__(None, None, None)
            self.assertEqual(lease.exits, 1)
            self.assertIsNone(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__resource"
            ))
            self.assertIsNone(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__context_manager"
            ))

            failing_lease = CountingLease()
            failing_lease.__enter__()
            failing_manager = AsyncResponseContext()
            failing_manager.fail_exit = True
            failing_manager_ref = weakref.ref(failing_manager)
            failing_facade = providers._AuthorizedStreamingResult(
                failing_manager, failing_lease, context_managed=True
            )
            failing_manager = None
            await failing_facade.__aenter__()
            with self.assertRaises(providers.CustomAPIRequestError):
                await failing_facade.__aexit__(None, None, None)
            gc.collect()
            self.assertIsNone(failing_manager_ref())
            self.assertEqual(failing_lease.exits, 1)
            self.assertIsNone(object.__getattribute__(
                failing_facade, "_AuthorizedStreamingResult__resource"
            ))
            self.assertIsNone(object.__getattribute__(
                failing_facade, "_AuthorizedStreamingResult__context_manager"
            ))

            primary_lease = CountingLease()
            primary_lease.__enter__()
            primary_manager = AsyncResponseContext()
            primary_manager.fail_exit = True
            primary_manager_ref = weakref.ref(primary_manager)
            primary_facade = providers._AuthorizedStreamingResult(
                primary_manager, primary_lease, context_managed=True
            )
            primary_manager = None
            await primary_facade.__aenter__()
            primary_exception = ValueError("original application failure")
            result = await primary_facade.__aexit__(
                ValueError, primary_exception, primary_exception.__traceback__
            )
            self.assertFalse(result)
            gc.collect()
            self.assertIsNone(primary_manager_ref())
            self.assertEqual(primary_lease.exits, 1)
            self.assertIsNone(object.__getattribute__(
                primary_facade, "_AuthorizedStreamingResult__resource"
            ))
            self.assertIsNone(object.__getattribute__(
                primary_facade, "_AuthorizedStreamingResult__context_manager"
            ))

        asyncio.run(exercise())


    def test_f01_explicit_close_terminates_retained_sync_iterator(self):
        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class CountingStream:
            def __init__(inner_self):
                inner_self.client = object()
                inner_self.values = iter(("first", "second"))

            def __iter__(inner_self):
                return inner_self

            def __next__(inner_self):
                return next(inner_self.values)

            def close(inner_self):
                inner_self.client = None

        CountingStream.__module__ = "openai._streaming"
        CountingStream.__name__ = "Stream"

        def create_iterator():
            resource = CountingStream()
            resource_ref = weakref.ref(resource)
            lease = CountingLease()
            lease.__enter__()
            facade = providers._AuthorizedStreamingResult(resource, lease)
            iterator = iter(facade)
            self.assertEqual(next(iterator), "first")
            resource = None
            return facade, iterator, resource_ref, lease

        facade, iterator, resource_ref, lease = create_iterator()
        facade.close()
        gc.collect()
        self.assertIsNone(iterator.gi_frame)
        self.assertIsNone(resource_ref())
        self.assertEqual(lease.exits, 1)

    def test_f01_parent_async_context_closes_borrowed_async_iterator(self):
        references = {}

        class FakeAsyncStream:
            def __init__(inner_self, response, client):
                inner_self.response = response
                inner_self.client = client
                inner_self.yielded = False
                references["stream"] = weakref.ref(inner_self)

            def __aiter__(inner_self):
                return inner_self

            async def __anext__(inner_self):
                if inner_self.yielded:
                    raise StopAsyncIteration
                inner_self.yielded = True
                return "chunk"

            async def aclose(inner_self):
                inner_self.response = None
                inner_self.client = None

        FakeAsyncStream.__module__ = "openai._streaming"
        FakeAsyncStream.__name__ = "AsyncStream"

        class FakeAPIResponse:
            def __init__(inner_self, client):
                inner_self.client = client
                references["response"] = weakref.ref(inner_self)

            def parse(inner_self):
                return FakeAsyncStream(inner_self, inner_self.client)

            async def aclose(inner_self):
                inner_self.client = None

        FakeAPIResponse.__module__ = "openai._response"
        FakeAPIResponse.__name__ = "APIResponse"

        class FakeAsyncResponseContext:
            def __init__(inner_self, response):
                inner_self.response = response
                references["manager"] = weakref.ref(inner_self)

            async def __aenter__(inner_self):
                return inner_self.response

            async def __aexit__(inner_self, *_exc_info):
                inner_self.response = None
                return False

        async def exercise():
            class FakeSDKClient:
                pass

            class CountingLease:
                def __init__(lease_self):
                    lease_self.exits = 0

                def __enter__(lease_self):
                    return lease_self

                def __exit__(lease_self, *_exc_info):
                    lease_self.exits += 1
                    return False

            client = FakeSDKClient()
            references["client"] = weakref.ref(client)
            response = FakeAPIResponse(client)
            manager = FakeAsyncResponseContext(response)
            lease = CountingLease()
            lease.__enter__()
            facade = providers._AuthorizedStreamingResult(
                manager, lease, context_managed=True
            )
            client = response = manager = None

            async with facade as response_facade:
                child = response_facade.parse()
                iterator = child.__aiter__()
                self.assertEqual(await iterator.__anext__(), "chunk")
                self.assertIsNotNone(iterator.ag_frame)

            response_facade = None
            gc.collect()
            self.assertIsNone(iterator.ag_frame)
            for key in ("stream", "response", "manager", "client"):
                self.assertIsNone(references[key](), key)
            self.assertEqual(lease.exits, 1)
            with self.assertRaisesRegex(RuntimeError, "context has ended"):
                child.__aiter__()

        asyncio.run(exercise())


    def test_f03_only_chat_completions_sdk_resources_are_exposed(self):
        requests = []
        payload = {
            "id": "chatcmpl-allowed",
            "object": "chat.completion",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": "allowed"},
                "finish_reason": "stop",
            }],
        }

        def respond(request):
            requests.append(request)
            return httpx.Response(200, json=payload)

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
        denied_operations = (
            partial(getattr, guarded, "files"),
            partial(getattr, guarded, "files"),
            partial(getattr, guarded, "responses"),
            partial(getattr, guarded, "embeddings"),
            partial(getattr, guarded, "realtime"),
            partial(getattr, guarded, "vector_stores"),
            partial(getattr, guarded, "audio"),
        )
        for operation in denied_operations:
            with self.subTest(operation=operation):
                denied_error = self._capture_exception(operation, AttributeError)
                self._assert_clean_sdk_traceback(
                    denied_error, (snapshot, guarded, http_client, snapshot.credential)
                )
                self.assertEqual(requests, [])

        result = guarded.chat.completions.create(
            model="model-a", messages=[{"role": "user", "content": "test"}]
        )
        self.assertEqual(result.choices[0].message.content, "allowed")
        self.assertEqual(len(requests), 1)
        self.assertEqual(
            str(requests[0].url), "https://api.example.com/v1/chat/completions"
        )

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


    def test_f01_sync_context_exit_race_rejects_late_parser_transfer(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        parser_started = threading.Event()
        parser_resume = threading.Event()
        exit_started = threading.Event()
        exit_resume = threading.Event()
        stream_closed = threading.Event()
        references = {}

        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class FakeClient:
            pass

        class FakeStream:
            def __init__(inner_self, response, client):
                inner_self.response = response
                inner_self.client = client
                references["stream"] = weakref.ref(inner_self)

            def __iter__(inner_self):
                yield "chunk"

            def close(inner_self):
                inner_self.response = None
                inner_self.client = None
                stream_closed.set()

        FakeStream.__module__ = "openai._streaming"
        FakeStream.__name__ = "Stream"

        class FakeAPIResponse:
            def __init__(inner_self, client):
                inner_self.client = client
                references["response"] = weakref.ref(inner_self)

            def parse(inner_self):
                parser_started.set()
                if not parser_resume.wait(5):
                    raise TimeoutError("parser synchronization timed out")
                return FakeStream(inner_self, inner_self.client)

            def close(inner_self):
                inner_self.client = None

        FakeAPIResponse.__module__ = "openai._response"
        FakeAPIResponse.__name__ = "APIResponse"

        class FakeResponseContext:
            def __init__(inner_self, response):
                inner_self.response = response
                references["manager"] = weakref.ref(inner_self)

            def __enter__(inner_self):
                return inner_self.response

            def __exit__(inner_self, *_exc_info):
                exit_started.set()
                if not exit_resume.wait(5):
                    raise TimeoutError("context-exit synchronization timed out")
                response = inner_self.response
                inner_self.response = None
                response.close()
                return False

        client = FakeClient()
        references["client"] = weakref.ref(client)
        response = FakeAPIResponse(client)
        manager = FakeResponseContext(response)
        lease = CountingLease()
        lease.__enter__()
        facade = providers._AuthorizedStreamingResult(
            manager, lease, context_managed=True
        )
        facade.__enter__()
        client = response = manager = None

        with ThreadPoolExecutor(max_workers=2) as executor:
            parser_future = executor.submit(facade.parse)
            self.assertTrue(parser_started.wait(5))
            exit_future = executor.submit(facade.__exit__, None, None, None)
            self.assertTrue(exit_started.wait(5))
            self.assertTrue(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__context_entered"
            ))
            self.assertTrue(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__borrowed_context_invalidated"
            ))
            self.assertIs(
                object.__getattribute__(facade, "_AuthorizedStreamingResult__lease"),
                lease,
            )
            self.assertEqual(lease.exits, 0)

            parser_resume.set()
            with self.assertRaises(providers.CustomAPIRequestError) as rejected:
                parser_future.result(timeout=5)
            self.assertEqual(rejected.exception.sdk_error_type, "RuntimeError")
            self.assertTrue(stream_closed.wait(5))
            self.assertIs(
                object.__getattribute__(facade, "_AuthorizedStreamingResult__lease"),
                lease,
            )

            exit_resume.set()
            self.assertFalse(exit_future.result(timeout=5))
            parser_future = exit_future = None

        self.assertEqual(lease.exits, 1)
        self.assertFalse(facade.__exit__(None, None, None))
        self.assertEqual(lease.exits, 1)
        self.assertIsNone(object.__getattribute__(
            facade, "_AuthorizedStreamingResult__resource"
        ))
        self.assertIsNone(object.__getattribute__(
            facade, "_AuthorizedStreamingResult__context_manager"
        ))
        self.assertIsNone(object.__getattribute__(
            facade, "_AuthorizedStreamingResult__lease"
        ))
        with self.assertRaisesRegex(RuntimeError, "context has ended"):
            facade.parse()

        gc.collect()
        for name in ("stream", "response", "manager", "client"):
            self.assertIsNone(references[name](), name)

    def test_f01_async_context_exit_race_rejects_late_parser_transfer(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        parser_started = threading.Event()
        parser_resume = threading.Event()
        exit_started = threading.Event()
        exit_resume = threading.Event()
        stream_closed = threading.Event()
        references = {}

        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class FakeClient:
            pass

        class FakeAsyncStream:
            def __init__(inner_self, response, client):
                inner_self.response = response
                inner_self.client = client
                references["stream"] = weakref.ref(inner_self)

            def __aiter__(inner_self):
                return inner_self

            async def __anext__(inner_self):
                raise StopAsyncIteration

            def close(inner_self):
                inner_self.response = None
                inner_self.client = None
                stream_closed.set()

            async def aclose(inner_self):
                inner_self.close()

        FakeAsyncStream.__module__ = "openai._streaming"
        FakeAsyncStream.__name__ = "AsyncStream"

        class FakeAPIResponse:
            def __init__(inner_self, client):
                inner_self.client = client
                references["response"] = weakref.ref(inner_self)

            def parse(inner_self):
                parser_started.set()
                if not parser_resume.wait(5):
                    raise TimeoutError("async parser synchronization timed out")
                return FakeAsyncStream(inner_self, inner_self.client)

            async def aclose(inner_self):
                inner_self.client = None

        FakeAPIResponse.__module__ = "openai._response"
        FakeAPIResponse.__name__ = "APIResponse"

        class FakeAsyncResponseContext:
            def __init__(inner_self, response):
                inner_self.response = response
                references["manager"] = weakref.ref(inner_self)

            async def __aenter__(inner_self):
                return inner_self.response

            async def __aexit__(inner_self, *_exc_info):
                exit_started.set()
                if not await asyncio.to_thread(exit_resume.wait, 5):
                    raise TimeoutError("async context-exit synchronization timed out")
                response = inner_self.response
                inner_self.response = None
                await response.aclose()
                return False

        async def exercise():
            client = FakeClient()
            references["client"] = weakref.ref(client)
            response = FakeAPIResponse(client)
            manager = FakeAsyncResponseContext(response)
            lease = CountingLease()
            lease.__enter__()
            facade = providers._AuthorizedStreamingResult(
                manager, lease, context_managed=True
            )
            await facade.__aenter__()
            client = response = manager = None

            with ThreadPoolExecutor(max_workers=1) as executor:
                parser_future = executor.submit(facade.parse)
                self.assertTrue(await asyncio.to_thread(parser_started.wait, 5))
                exit_task = asyncio.create_task(facade.__aexit__(None, None, None))
                self.assertTrue(await asyncio.to_thread(exit_started.wait, 5))
                self.assertTrue(object.__getattribute__(
                    facade, "_AuthorizedStreamingResult__context_entered"
                ))
                self.assertTrue(object.__getattribute__(
                    facade, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                ))
                self.assertIs(
                    object.__getattribute__(facade, "_AuthorizedStreamingResult__lease"),
                    lease,
                )
                self.assertEqual(lease.exits, 0)

                parser_resume.set()
                with self.assertRaises(providers.CustomAPIRequestError) as rejected:
                    await asyncio.wrap_future(parser_future)
                self.assertEqual(rejected.exception.sdk_error_type, "RuntimeError")
                self.assertTrue(stream_closed.wait(5))
                self.assertIs(
                    object.__getattribute__(facade, "_AuthorizedStreamingResult__lease"),
                    lease,
                )

                exit_resume.set()
                self.assertFalse(await exit_task)
                parser_future = None

            self.assertEqual(lease.exits, 1)
            self.assertFalse(await facade.__aexit__(None, None, None))
            self.assertEqual(lease.exits, 1)
            self.assertIsNone(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__resource"
            ))
            self.assertIsNone(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__context_manager"
            ))
            self.assertIsNone(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__lease"
            ))
            with self.assertRaisesRegex(RuntimeError, "context has ended"):
                facade.parse()

        asyncio.run(exercise())
        gc.collect()
        for name in ("stream", "response", "manager", "client"):
            self.assertIsNone(references[name](), name)

    def test_f01_real_openai_351_streaming_context_exit_race(self):
        import openai
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from openai._response import APIResponse, ResponseContextManager
        from openai._streaming import Stream

        self.assertEqual(openai.__version__, "3.51.0")
        parser_started = threading.Event()
        parser_resume = threading.Event()
        exit_started = threading.Event()
        exit_resume = threading.Event()
        references = {}
        requests = []
        lease_exits = []
        stream_close_calls = []
        response_close_calls = []
        sse = (
            'data: {"id":"chatcmpl-race","object":"chat.completion.chunk",'
            '"created":1,"model":"model-a","choices":[{"index":0,'
            '"delta":{"content":"x"},"finish_reason":null}]}\n\n'
            "data: [DONE]\n\n"
        )

        def respond(request):
            requests.append(request)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=sse.encode("utf-8"),
            )

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        self.addCleanup(http_client.close)
        factory = lambda endpoint, credential: OpenAI(
            api_key=credential,
            base_url=endpoint,
            http_client=http_client,
            timeout=10,
            max_retries=0,
        )
        with patch.object(
            providers, "_custom_api_client_from_snapshot", side_effect=factory
        ):
            snapshot = self._snapshot()
        guarded = providers.guard_custom_api_client(snapshot)

        original_enter = ResponseContextManager.__enter__
        original_exit = ResponseContextManager.__exit__
        original_parse = APIResponse.parse
        original_stream_close = Stream.close
        original_response_close = APIResponse.close
        original_lease_exit = providers._AuthorizedExecutionLease.__exit__

        def capture_enter(manager):
            response = original_enter(manager)
            references["manager"] = weakref.ref(manager)
            references["response"] = weakref.ref(response)
            return response

        def pause_parse(response, *args, **kwargs):
            parser_started.set()
            if not parser_resume.wait(5):
                raise TimeoutError("real SDK parser synchronization timed out")
            parsed = original_parse(response, *args, **kwargs)
            references["stream_type"] = (type(parsed).__module__, type(parsed).__name__)
            references["stream"] = weakref.ref(parsed)
            return parsed

        def pause_exit(manager, *exc_info):
            exit_started.set()
            if not exit_resume.wait(5):
                raise TimeoutError("real SDK context-exit synchronization timed out")
            return original_exit(manager, *exc_info)

        def count_stream_close(stream):
            stream_close_calls.append(stream)
            return original_stream_close(stream)

        def count_response_close(response):
            response_close_calls.append(response)
            return original_response_close(response)

        def count_lease_exit(lease, *exc_info):
            lease_exits.append(lease)
            return original_lease_exit(lease, *exc_info)

        with (
            patch.object(ResponseContextManager, "__enter__", capture_enter),
            patch.object(ResponseContextManager, "__exit__", pause_exit),
            patch.object(APIResponse, "parse", pause_parse),
            patch.object(Stream, "close", count_stream_close),
            patch.object(APIResponse, "close", count_response_close),
            patch.object(
                providers._AuthorizedExecutionLease, "__exit__", count_lease_exit
            ),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            facade = guarded.chat.completions.with_streaming_response.create(
                model="model-a",
                messages=[{"role": "user", "content": "offline lifecycle race"}],
                stream=True,
            )
            facade.__enter__()
            parser_future = executor.submit(facade.parse)
            self.assertTrue(parser_started.wait(5))
            exit_future = executor.submit(facade.__exit__, None, None, None)
            self.assertTrue(exit_started.wait(5))

            parser_resume.set()
            with self.assertRaises(providers.CustomAPIRequestError) as rejected:
                parser_future.result(timeout=5)
            self.assertEqual(rejected.exception.sdk_error_type, "RuntimeError")
            self.assertEqual(references["stream_type"], ("openai", "Stream"))
            parsed_stream = references["stream"]()
            self.assertIsNotNone(parsed_stream)
            self.assertEqual(stream_close_calls, [])
            self.assertIsNotNone(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__lease"
            ))
            self.assertFalse(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__released"
            ))

            exit_resume.set()
            self.assertIsNone(exit_future.result(timeout=5))
            parser_future = exit_future = None

        self.assertEqual(len(requests), 1)
        self.assertEqual(stream_close_calls, [])
        self.assertEqual(response_close_calls, [references["response"]()])
        self.assertEqual(len(lease_exits), 1)
        self.assertIsNone(object.__getattribute__(
            facade, "_AuthorizedStreamingResult__resource"
        ))
        self.assertIsNone(object.__getattribute__(
            facade, "_AuthorizedStreamingResult__context_manager"
        ))
        self.assertIsNone(object.__getattribute__(
            facade, "_AuthorizedStreamingResult__lease"
        ))
        parsed_stream = None
        response_close_calls.clear()
        gc.collect()
        for name in ("manager", "response", "stream"):
            self.assertIsNone(references[name](), name)

    def test_f01_context_and_lease_cleanup_failures_preserve_original_exception(self):
        references = {}

        class FailingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                raise RuntimeError("lease cleanup failure")

        class FakeClient:
            pass

        class FailingResponse:
            def __init__(inner_self, client):
                inner_self.client = client
                references["response"] = weakref.ref(inner_self)

            def close(inner_self):
                raise RuntimeError("response cleanup failure")

        FailingResponse.__module__ = "openai._response"
        FailingResponse.__name__ = "APIResponse"

        class FailingContext:
            def __init__(inner_self, response):
                inner_self.response = response
                references["manager"] = weakref.ref(inner_self)

            def __enter__(inner_self):
                return inner_self.response

            def __exit__(inner_self, *_exc_info):
                raise RuntimeError("SDK context exit failure")

        client = FakeClient()
        references["client"] = weakref.ref(client)
        response = FailingResponse(client)
        manager = FailingContext(response)
        lease = FailingLease()
        lease.__enter__()
        facade = providers._AuthorizedStreamingResult(
            manager, lease, context_managed=True
        )
        client = response = manager = None
        original = ValueError("original application failure")

        with self.assertRaises(ValueError) as raised:
            with facade:
                raise original

        self.assertIs(raised.exception, original)
        self.assertEqual(lease.exits, 1)
        self.assertIsNone(object.__getattribute__(
            facade, "_AuthorizedStreamingResult__resource"
        ))
        self.assertIsNone(object.__getattribute__(
            facade, "_AuthorizedStreamingResult__context_manager"
        ))
        self.assertIsNone(object.__getattribute__(
            facade, "_AuthorizedStreamingResult__lease"
        ))
        gc.collect()
        for name in ("response", "manager", "client"):
            self.assertIsNone(references[name](), name)



    def _exercise_f01_parser_registration_exit_race(self, *, asynchronous):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        registration_paused = threading.Event()
        registration_resume = threading.Event()
        sdk_exit_started = threading.Event()
        sdk_exit_resume = threading.Event()
        stream_closed = threading.Event()
        references = {}

        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class FakeClient:
            pass

        class FakeStream:
            def __init__(inner_self, response, client):
                inner_self.response = response
                inner_self.client = client
                inner_self.closed = False
                references["stream"] = weakref.ref(inner_self)

            def __iter__(inner_self):
                yield "chunk"

            def close(inner_self):
                if not inner_self.closed:
                    inner_self.closed = True
                    inner_self.response = None
                    inner_self.client = None
                stream_closed.set()

        FakeStream.__module__ = "openai"
        FakeStream.__name__ = "Stream"

        class FakeAPIResponse:
            def __init__(inner_self, client):
                inner_self.client = client
                inner_self.closed = False
                references["response"] = weakref.ref(inner_self)

            def parse(inner_self):
                return FakeStream(inner_self, inner_self.client)

            def close(inner_self):
                if not inner_self.closed:
                    inner_self.closed = True
                    inner_self.client = None

            async def aclose(inner_self):
                inner_self.close()

        FakeAPIResponse.__module__ = "openai._response"
        FakeAPIResponse.__name__ = "APIResponse"

        class FakeContext:
            def __init__(inner_self, response):
                inner_self.response = response
                references["manager"] = weakref.ref(inner_self)

            def __enter__(inner_self):
                return inner_self.response

            def __exit__(inner_self, *_exc_info):
                sdk_exit_started.set()
                if not sdk_exit_resume.wait(5):
                    raise TimeoutError("SDK sync exit synchronization timed out")
                response = inner_self.response
                inner_self.response = None
                response.close()
                return False

            async def __aenter__(inner_self):
                return inner_self.response

            async def __aexit__(inner_self, *_exc_info):
                sdk_exit_started.set()
                if not await asyncio.to_thread(sdk_exit_resume.wait, 5):
                    raise TimeoutError("SDK async exit synchronization timed out")
                response = inner_self.response
                inner_self.response = None
                await response.aclose()
                return False

        original_register = providers._AuthorizedStreamingResult._register_borrowed_stream

        def pause_before_registration(parent, child):
            references["child"] = weakref.ref(child)
            registration_paused.set()
            if not registration_resume.wait(5):
                raise TimeoutError("registration synchronization timed out")
            return original_register(parent, child)

        def inspect_parent(facade, lease, response):
            self.assertTrue(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__context_entered"
            ))
            self.assertTrue(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__borrowed_context_invalidated"
            ))
            self.assertFalse(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__released"
            ))
            self.assertIs(
                object.__getattribute__(facade, "_AuthorizedStreamingResult__lease"),
                lease,
            )
            self.assertIs(
                object.__getattribute__(facade, "_AuthorizedStreamingResult__resource"),
                response,
            )
            self.assertFalse(response.closed)
            self.assertEqual(lease.exits, 0)

        client = FakeClient()
        references["client"] = weakref.ref(client)
        response = FakeAPIResponse(client)
        manager = FakeContext(response)
        lease = CountingLease()
        lease.__enter__()
        facade = providers._AuthorizedStreamingResult(
            manager, lease, context_managed=True
        )
        if asynchronous:
            async def exercise():
                await facade.__aenter__()
                with (
                    patch.object(
                        providers._AuthorizedStreamingResult,
                        "_register_borrowed_stream",
                        pause_before_registration,
                    ),
                    ThreadPoolExecutor(max_workers=1) as executor,
                ):
                    parser_future = executor.submit(facade.parse)
                    self.assertTrue(await asyncio.to_thread(registration_paused.wait, 5))
                    exit_task = asyncio.create_task(
                        facade.__aexit__(None, None, None)
                    )
                    self.assertTrue(await asyncio.to_thread(sdk_exit_started.wait, 5))
                    inspect_parent(facade, lease, response)
                    registration_resume.set()
                    with self.assertRaisesRegex(
                        RuntimeError, "streaming response context has ended"
                    ):
                        await asyncio.wrap_future(parser_future)
                    self.assertTrue(stream_closed.is_set())
                    self.assertIsNone(references["stream"]())
                    inspect_parent(facade, lease, response)
                    sdk_exit_resume.set()
                    self.assertFalse(await exit_task)
                    parser_future = None

            asyncio.run(exercise())
        else:
            facade.__enter__()
            with (
                patch.object(
                    providers._AuthorizedStreamingResult,
                    "_register_borrowed_stream",
                    pause_before_registration,
                ),
                ThreadPoolExecutor(max_workers=2) as executor,
            ):
                parser_future = executor.submit(facade.parse)
                self.assertTrue(registration_paused.wait(5))
                exit_future = executor.submit(facade.__exit__, None, None, None)
                self.assertTrue(sdk_exit_started.wait(5))
                inspect_parent(facade, lease, response)
                registration_resume.set()
                with self.assertRaisesRegex(
                    RuntimeError, "streaming response context has ended"
                ):
                    parser_future.result(timeout=5)
                self.assertTrue(stream_closed.is_set())
                self.assertIsNone(references["stream"]())
                inspect_parent(facade, lease, response)
                sdk_exit_resume.set()
                self.assertFalse(exit_future.result(timeout=5))
                parser_future = exit_future = None

        self.assertEqual(lease.exits, 1)
        if asynchronous:
            self.assertFalse(asyncio.run(facade.__aexit__(None, None, None)))
        else:
            self.assertFalse(facade.__exit__(None, None, None))
        self.assertEqual(lease.exits, 1)
        for name in ("resource", "context_manager", "lease"):
            self.assertIsNone(object.__getattribute__(
                facade, f"_AuthorizedStreamingResult__{name}"
            ))
        client = response = manager = None
        gc.collect()
        for name in ("stream", "child", "response", "manager", "client"):
            self.assertIsNone(references[name](), name)

    def test_f01_sync_parser_registration_race_rejects_candidate_before_lock(self):
        self._exercise_f01_parser_registration_exit_race(asynchronous=False)

    def test_f01_async_parser_registration_race_rejects_candidate_before_lock(self):
        self._exercise_f01_parser_registration_exit_race(asynchronous=True)

    def _exercise_f01_context_entry_exit_race(self, *, asynchronous):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        entry_started = threading.Event()
        entry_resume = threading.Event()
        references = {}

        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class FakeClient:
            pass

        class FakeAPIResponse:
            def __init__(inner_self, client):
                inner_self.client = client
                inner_self.closed = False
                references["response"] = weakref.ref(inner_self)

            def close(inner_self):
                if not inner_self.closed:
                    inner_self.closed = True
                    inner_self.client = None

            async def aclose(inner_self):
                inner_self.close()

        FakeAPIResponse.__module__ = "openai._response"
        FakeAPIResponse.__name__ = "APIResponse"

        class FakeContext:
            def __init__(inner_self, response):
                inner_self.response = response
                inner_self.exit_calls = 0
                references["manager"] = weakref.ref(inner_self)

            def __enter__(inner_self):
                entry_started.set()
                if not entry_resume.wait(5):
                    raise TimeoutError("SDK sync entry synchronization timed out")
                return inner_self.response

            def __exit__(inner_self, *_exc_info):
                inner_self.exit_calls += 1
                response = inner_self.response
                inner_self.response = None
                response.close()
                return False

            async def __aenter__(inner_self):
                entry_started.set()
                if not await asyncio.to_thread(entry_resume.wait, 5):
                    raise TimeoutError("SDK async entry synchronization timed out")
                return inner_self.response

            async def __aexit__(inner_self, *_exc_info):
                inner_self.exit_calls += 1
                response = inner_self.response
                inner_self.response = None
                await response.aclose()
                return False

        client = FakeClient()
        references["client"] = weakref.ref(client)
        response = FakeAPIResponse(client)
        manager = FakeContext(response)
        lease = CountingLease()
        lease.__enter__()
        facade = providers._AuthorizedStreamingResult(
            manager, lease, context_managed=True
        )

        if asynchronous:
            async def exercise():
                entry_task = asyncio.create_task(facade.__aenter__())
                self.assertTrue(await asyncio.to_thread(entry_started.wait, 5))
                try:
                    with self.assertRaisesRegex(
                        RuntimeError, "cannot exit while entry is in progress"
                    ):
                        await facade.__aexit__(None, None, None)
                    self.assertTrue(object.__getattribute__(
                        facade, "_AuthorizedStreamingResult__context_entering"
                    ))
                    self.assertFalse(object.__getattribute__(
                        facade, "_AuthorizedStreamingResult__context_entered"
                    ))
                    self.assertFalse(object.__getattribute__(
                        facade, "_AuthorizedStreamingResult__released"
                    ))
                    self.assertIs(
                        object.__getattribute__(
                            facade, "_AuthorizedStreamingResult__resource"
                        ),
                        manager,
                    )
                    self.assertIs(
                        object.__getattribute__(
                            facade, "_AuthorizedStreamingResult__context_manager"
                        ),
                        manager,
                    )
                    self.assertIs(
                        object.__getattribute__(
                            facade, "_AuthorizedStreamingResult__lease"
                        ),
                        lease,
                    )
                    self.assertEqual(manager.exit_calls, 0)
                    self.assertEqual(lease.exits, 0)
                finally:
                    entry_resume.set()
                self.assertIs(await entry_task, facade)
                self.assertFalse(object.__getattribute__(
                    facade, "_AuthorizedStreamingResult__context_entering"
                ))
                self.assertTrue(object.__getattribute__(
                    facade, "_AuthorizedStreamingResult__context_entered"
                ))
                self.assertIs(
                    object.__getattribute__(
                        facade, "_AuthorizedStreamingResult__resource"
                    ),
                    response,
                )
                self.assertFalse(await facade.__aexit__(None, None, None))

            asyncio.run(exercise())
        else:
            with ThreadPoolExecutor(max_workers=1) as executor:
                entry_future = executor.submit(facade.__enter__)
                self.assertTrue(entry_started.wait(5))
                try:
                    with self.assertRaisesRegex(
                        RuntimeError, "cannot exit while entry is in progress"
                    ):
                        facade.__exit__(None, None, None)
                    self.assertTrue(object.__getattribute__(
                        facade, "_AuthorizedStreamingResult__context_entering"
                    ))
                    self.assertFalse(object.__getattribute__(
                        facade, "_AuthorizedStreamingResult__context_entered"
                    ))
                    self.assertFalse(object.__getattribute__(
                        facade, "_AuthorizedStreamingResult__released"
                    ))
                    self.assertIs(
                        object.__getattribute__(
                            facade, "_AuthorizedStreamingResult__resource"
                        ),
                        manager,
                    )
                    self.assertIs(
                        object.__getattribute__(
                            facade, "_AuthorizedStreamingResult__context_manager"
                        ),
                        manager,
                    )
                    self.assertIs(
                        object.__getattribute__(
                            facade, "_AuthorizedStreamingResult__lease"
                        ),
                        lease,
                    )
                    self.assertEqual(manager.exit_calls, 0)
                    self.assertEqual(lease.exits, 0)
                finally:
                    entry_resume.set()
                self.assertIs(entry_future.result(timeout=5), facade)
            self.assertFalse(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__context_entering"
            ))
            self.assertTrue(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__context_entered"
            ))
            self.assertIs(
                object.__getattribute__(
                    facade, "_AuthorizedStreamingResult__resource"
                ),
                response,
            )
            self.assertFalse(facade.__exit__(None, None, None))

        self.assertEqual(manager.exit_calls, 1)
        self.assertEqual(lease.exits, 1)
        self.assertTrue(response.closed)
        client = response = manager = None
        for name in ("resource", "context_manager", "lease"):
            self.assertIsNone(object.__getattribute__(
                facade, f"_AuthorizedStreamingResult__{name}"
            ))
        gc.collect()
        for name in ("response", "manager", "client"):
            self.assertIsNone(references[name](), name)

    def test_f01_sync_context_entry_exit_overlap_is_rejected(self):
        self._exercise_f01_context_entry_exit_race(asynchronous=False)

    def test_f01_async_context_entry_exit_overlap_is_rejected(self):
        self._exercise_f01_context_entry_exit_race(asynchronous=True)



    def test_f01_real_openai_351_parse_overlaps_original_sdk_response_close(self):
        import openai
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from openai import Stream
        from openai._response import APIResponse, ResponseContextManager

        self.assertEqual(openai.__version__, "3.51.0")
        stream_constructed = threading.Event()
        stream_resume = threading.Event()
        sdk_exit_completed = threading.Event()
        references = {}
        requests = []
        lease_exits = []
        stream_close_calls = []
        response_close_calls = []
        sse = (
            'data: {"id":"chatcmpl-overlap","object":"chat.completion.chunk",'
            '"created":1,"model":"model-a","choices":[{"index":0,'
            '"delta":{"content":"x"},"finish_reason":null}]}\n\n'
            "data: [DONE]\n\n"
        )

        def respond(request):
            requests.append(request)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=sse.encode("utf-8"),
            )

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        self.addCleanup(http_client.close)

        def factory(endpoint, credential):
            client = OpenAI(
                api_key=credential,
                base_url=endpoint,
                http_client=http_client,
                timeout=10,
                max_retries=0,
            )
            references["client"] = weakref.ref(client)
            return client

        with patch.object(
            providers, "_custom_api_client_from_snapshot", side_effect=factory
        ):
            snapshot = self._snapshot()
        references["authorization"] = weakref.ref(snapshot)
        guarded = providers.guard_custom_api_client(snapshot)

        original_enter = ResponseContextManager.__enter__
        original_exit = ResponseContextManager.__exit__
        original_stream_init = Stream.__init__
        original_stream_close = Stream.close
        original_response_close = APIResponse.close
        original_lease_exit = providers._AuthorizedExecutionLease.__exit__

        def capture_enter(manager):
            response = original_enter(manager)
            references["manager"] = weakref.ref(manager)
            references["response"] = weakref.ref(response)
            references["response_id"] = id(response)
            http_response = response.http_response
            references["http_response"] = weakref.ref(http_response)
            return response

        def pause_inside_stream_constructor(stream, *args, **kwargs):
            references["stream"] = weakref.ref(stream)
            references["stream_type"] = (type(stream).__module__, type(stream).__name__)
            stream_constructed.set()
            if not stream_resume.wait(5):
                raise TimeoutError("real SDK Stream constructor synchronization timed out")
            original_stream_init(stream, *args, **kwargs)

        def count_stream_close(stream):
            stream_close_calls.append(id(stream))
            return original_stream_close(stream)

        def count_response_close(response):
            response_close_calls.append(id(response))
            return original_response_close(response)

        def run_original_sdk_exit(manager, *exc_info):
            try:
                return original_exit(manager, *exc_info)
            finally:
                sdk_exit_completed.set()

        def count_lease_exit(lease, *exc_info):
            lease_exits.append(id(lease))
            return original_lease_exit(lease, *exc_info)

        with (
            patch.object(ResponseContextManager, "__enter__", capture_enter),
            patch.object(ResponseContextManager, "__exit__", run_original_sdk_exit),
            patch.object(Stream, "__init__", pause_inside_stream_constructor),
            patch.object(Stream, "close", count_stream_close),
            patch.object(APIResponse, "close", count_response_close),
            patch.object(
                providers._AuthorizedExecutionLease, "__exit__", count_lease_exit
            ),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            facade = guarded.chat.completions.with_streaming_response.create(
                model="model-a",
                messages=[{"role": "user", "content": "offline SDK close overlap"}],
                stream=True,
            )
            facade.__enter__()
            parser_future = executor.submit(facade.parse)
            self.assertTrue(stream_constructed.wait(5))
            self.assertEqual(references["stream_type"], ("openai", "Stream"))

            exit_future = executor.submit(facade.__exit__, None, None, None)
            self.assertTrue(sdk_exit_completed.wait(5))
            self.assertIsNone(exit_future.result(timeout=5))
            self.assertTrue(references["http_response"]().is_closed)
            self.assertEqual(len(lease_exits), 1)
            self.assertEqual(response_close_calls, [references["response_id"]])
            self.assertIsNone(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__resource"
            ))
            self.assertIsNone(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__context_manager"
            ))
            self.assertIsNone(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__lease"
            ))

            # The original APIResponse.parse implementation has reached the
            # real Stream constructor. Its constructor call is paused while the
            # original ResponseContextManager.__exit__ closes the HTTPX response
            # and the application facade releases its lease.
            stream_resume.set()
            with self.assertRaises(providers.CustomAPIRequestError) as rejected:
                parser_future.result(timeout=5)
            self.assertEqual(rejected.exception.sdk_error_type, "RuntimeError")
            # The SDK parent context owns the raw response. It closes it once;
            # the unpublished late Stream candidate is detached, not closed as
            # a second owner of that same HTTP response.
            self.assertEqual(stream_close_calls, [])
            self.assertEqual(response_close_calls, [references["response_id"]])
            self.assertFalse(facade.__exit__(None, None, None))
            self.assertEqual(len(lease_exits), 1)
            parser_future = exit_future = None

        self.assertEqual(len(requests), 1)
        self.assertIsNone(object.__getattribute__(
            facade, "_AuthorizedStreamingResult__resource"
        ))
        http_response = None
        facade = guarded = snapshot = None
        gc.collect()
        for name in (
            "manager", "response", "http_response", "stream",
            "client", "authorization",
        ):
            self.assertIsNone(references[name](), name)



    def test_f01_async_cleanup_failures_continue_and_preserve_exception_precedence(self):
        async def exercise(*, application_failure, sdk_context_failure):
            calls = []
            references = {}

            class SDKContextExitFailure(Exception):
                pass

            class ChildIteratorCloseFailure(Exception):
                pass

            class ChildResourceCloseFailure(Exception):
                pass

            class ParentResourceCloseFailure(Exception):
                pass

            class LeaseExitFailure(Exception):
                pass

            class CountingLease:
                def __init__(inner_self):
                    inner_self.exits = 0

                def __enter__(inner_self):
                    return inner_self

                def __exit__(inner_self, *_exc_info):
                    inner_self.exits += 1
                    calls.append("lease")
                    raise LeaseExitFailure("lease stage failed")

            class FailingParentResource:
                async def aclose(inner_self):
                    calls.append("parent_resource")
                    raise ParentResourceCloseFailure("parent response close failed")

            class FailingChildResource:
                def __init__(inner_self):
                    references["child_resource"] = weakref.ref(inner_self)

                async def aclose(inner_self):
                    calls.append("child_resource")
                    raise ChildResourceCloseFailure("borrowed stream close failed")

            class FailingChildIterator:
                async def aclose(inner_self):
                    calls.append("child_iterator")
                    raise ChildIteratorCloseFailure("tracked iterator close failed")

            class FailingContext:
                def __init__(inner_self, response):
                    inner_self.response = response
                    references["manager"] = weakref.ref(inner_self)

                async def __aenter__(inner_self):
                    return inner_self.response

                async def __aexit__(inner_self, *_exc_info):
                    calls.append("sdk_context")
                    if sdk_context_failure:
                        raise SDKContextExitFailure("SDK context exit failed")
                    return False

            parent_resource = FailingParentResource()
            references["parent_resource"] = weakref.ref(parent_resource)
            manager = FailingContext(parent_resource)
            lease = CountingLease()
            lease.__enter__()
            parent = providers._AuthorizedStreamingResult(
                manager, lease, context_managed=True
            )
            await parent.__aenter__()

            child_resource = FailingChildResource()
            child = providers._AuthorizedStreamingResult(
                child_resource, providers._NoOpProviderLease(parent)
            )
            iterator = FailingChildIterator()
            self.assertTrue(type(child)._register_iterator(
                child, iterator, asynchronous=True
            ))
            self.assertTrue(type(parent)._register_borrowed_stream(parent, child))

            original = ValueError("application failure must win")
            if application_failure:
                try:
                    try:
                        raise original
                    except ValueError as error:
                        self.assertFalse(await parent.__aexit__(
                            type(error), error, error.__traceback__
                        ))
                        raise
                except ValueError as error:
                    self.assertIs(error, original)
                else:
                    self.fail("the application exception was unexpectedly suppressed")
            else:
                with self.assertRaises(providers.CustomAPIRequestError) as raised:
                    await parent.__aexit__(None, None, None)
                self.assertEqual(
                    raised.exception.sdk_error_type,
                    "SDKContextExitFailure" if sdk_context_failure
                    else "CustomAPIRequestError",
                )

            self.assertEqual(
                calls,
                ["sdk_context", "child_iterator", "child_resource",
                 "parent_resource", "lease"],
            )
            self.assertEqual(lease.exits, 1)
            for facade in (parent, child):
                for name in ("resource", "context_manager", "lease"):
                    self.assertIsNone(object.__getattribute__(
                        facade, f"_AuthorizedStreamingResult__{name}"
                    ))

            self.assertFalse(await parent.__aexit__(None, None, None))
            await type(child)._release_lease_async(child)
            self.assertEqual(lease.exits, 1)
            self.assertEqual(
                calls,
                ["sdk_context", "child_iterator", "child_resource",
                 "parent_resource", "lease"],
            )

            manager = parent_resource = child_resource = child = iterator = None
            gc.collect()
            gc.collect()
            for name in ("manager", "parent_resource", "child_resource"):
                self.assertIsNone(references[name](), name)

        asyncio.run(exercise(
            application_failure=False, sdk_context_failure=True
        ))
        asyncio.run(exercise(
            application_failure=False, sdk_context_failure=False
        ))
        asyncio.run(exercise(
            application_failure=True, sdk_context_failure=True
        ))

    def test_f01_async_cleanup_cancellation_continues_each_awaited_stage(self):
        from concurrent.futures import ThreadPoolExecutor

        async def exercise(cancel_stage):
            calls = []
            stage_entered = asyncio.Event()
            never_released = asyncio.Event()
            references = {}

            async def stage(name):
                calls.append(name)
                if name == cancel_stage:
                    stage_entered.set()
                    await never_released.wait()

            class CountingLease:
                def __init__(inner_self):
                    inner_self.exits = 0

                def __enter__(inner_self):
                    return inner_self

                def __exit__(inner_self, *_exc_info):
                    inner_self.exits += 1
                    calls.append("lease")
                    return False

            class ParentResource:
                async def aclose(inner_self):
                    await stage("parent_resource")

            class ChildResource:
                def __init__(inner_self):
                    references["child_resource"] = weakref.ref(inner_self)

                async def aclose(inner_self):
                    await stage("child_resource")

            class TrackedChildIterator:
                async def aclose(inner_self):
                    await stage("child_iterator")

            class AsyncContext:
                def __init__(inner_self, response):
                    inner_self.response = response
                    references["manager"] = weakref.ref(inner_self)

                async def __aenter__(inner_self):
                    return inner_self.response

                async def __aexit__(inner_self, *_exc_info):
                    await stage("sdk_context")
                    return False

            parent_resource = ParentResource()
            references["parent_resource"] = weakref.ref(parent_resource)
            manager = AsyncContext(parent_resource)
            lease = CountingLease()
            lease.__enter__()
            parent = providers._AuthorizedStreamingResult(
                manager, lease, context_managed=True
            )
            await parent.__aenter__()

            child_resource = ChildResource()
            child = providers._AuthorizedStreamingResult(
                child_resource, providers._NoOpProviderLease(parent)
            )
            iterator = TrackedChildIterator()
            self.assertTrue(type(child)._register_iterator(
                child, iterator, asynchronous=True
            ))
            self.assertTrue(type(parent)._register_borrowed_stream(parent, child))

            locks = (
                object.__getattribute__(
                    parent, "_AuthorizedStreamingResult__release_lock"
                ),
                object.__getattribute__(
                    child, "_AuthorizedStreamingResult__release_lock"
                ),
            )

            def acquire_lifecycle_locks():
                acquired = []
                for lock in locks:
                    held = lock.acquire(timeout=2)
                    acquired.append(held)
                    if held:
                        lock.release()
                return all(acquired)

            with ThreadPoolExecutor(max_workers=1) as executor:
                exit_task = asyncio.create_task(
                    parent.__aexit__(None, None, None)
                )
                try:
                    await asyncio.wait_for(stage_entered.wait(), timeout=5)
                    self.assertTrue(
                        await asyncio.wrap_future(
                            executor.submit(acquire_lifecycle_locks)
                        ),
                        "the lifecycle lock was held across an awaited cleanup stage",
                    )
                    exit_task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await exit_task
                finally:
                    never_released.set()
                    if not exit_task.done():
                        try:
                            await exit_task
                        except asyncio.CancelledError:
                            pass

            self.assertEqual(
                calls,
                ["sdk_context", "child_iterator", "child_resource",
                 "parent_resource", "lease"],
            )
            self.assertEqual(lease.exits, 1)
            for facade in (parent, child):
                for name in ("resource", "context_manager", "lease"):
                    self.assertIsNone(object.__getattribute__(
                        facade, f"_AuthorizedStreamingResult__{name}"
                    ))
            self.assertFalse(await parent.__aexit__(None, None, None))
            self.assertEqual(lease.exits, 1)
            manager = parent_resource = child_resource = child = iterator = None
            gc.collect()
            for name in ("manager", "parent_resource", "child_resource"):
                self.assertIsNone(references[name](), name)

        for stage_name in (
            "sdk_context", "child_iterator", "child_resource", "parent_resource"
        ):
            asyncio.run(exercise(stage_name))



    def _exercise_f01_parent_exit_during_borrowed_child_entry(self, *, asynchronous):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        entry_started = threading.Event()
        entry_resume = threading.Event()
        child_closed = threading.Event()
        references = {}

        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class ParentResponse:
            def __init__(inner_self):
                inner_self.closed = False
                references["parent_response"] = weakref.ref(inner_self)

            def close(inner_self):
                inner_self.closed = True

            async def aclose(inner_self):
                inner_self.close()

        class ParentContext:
            def __init__(inner_self, response):
                inner_self.response = response
                references["parent_context"] = weakref.ref(inner_self)

            def __enter__(inner_self):
                return inner_self.response

            def __exit__(inner_self, *_exc_info):
                response = inner_self.response
                inner_self.response = None
                response.close()
                return False

            async def __aenter__(inner_self):
                return inner_self.response

            async def __aexit__(inner_self, *_exc_info):
                response = inner_self.response
                inner_self.response = None
                await response.aclose()
                return False

        class BorrowedStream:
            def __init__(inner_self):
                inner_self.closed = False
                references["child_stream"] = weakref.ref(inner_self)

            def __enter__(inner_self):
                entry_started.set()
                if not entry_resume.wait(5):
                    raise TimeoutError("borrowed sync entry synchronization timed out")
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.close()
                return False

            async def __aenter__(inner_self):
                entry_started.set()
                if not await asyncio.to_thread(entry_resume.wait, 5):
                    raise TimeoutError("borrowed async entry synchronization timed out")
                return inner_self

            async def __aexit__(inner_self, *_exc_info):
                await inner_self.aclose()
                return False

            def close(inner_self):
                if not inner_self.closed:
                    inner_self.closed = True
                child_closed.set()

            async def aclose(inner_self):
                inner_self.close()

        parent_response = ParentResponse()
        parent_context = ParentContext(parent_response)
        parent_lease = CountingLease()
        parent_lease.__enter__()
        parent = providers._AuthorizedStreamingResult(
            parent_context, parent_lease, context_managed=True
        )
        child_stream = BorrowedStream()
        child = providers._AuthorizedStreamingResult(
            child_stream, providers._NoOpProviderLease(parent)
        )
        references["parent"] = weakref.ref(parent)
        references["child"] = weakref.ref(child)

        if asynchronous:
            async def exercise():
                await parent.__aenter__()
                self.assertTrue(type(parent)._register_borrowed_stream(parent, child))
                entry_task = asyncio.create_task(child.__aenter__())
                self.assertTrue(await asyncio.to_thread(entry_started.wait, 5))
                self.assertFalse(await parent.__aexit__(None, None, None))
                self.assertEqual(parent_lease.exits, 1)
                self.assertTrue(object.__getattribute__(
                    child, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                ))
                self.assertTrue(object.__getattribute__(
                    child, "_AuthorizedStreamingResult__context_entering"
                ))
                self.assertFalse(object.__getattribute__(
                    child, "_AuthorizedStreamingResult__released"
                ))
                self.assertIs(
                    object.__getattribute__(
                        child, "_AuthorizedStreamingResult__resource"
                    ),
                    child_stream,
                )
                entry_resume.set()
                with self.assertRaisesRegex(
                    RuntimeError, "streaming response context ended"
                ):
                    await entry_task
                self.assertTrue(child_closed.is_set())

            asyncio.run(exercise())
        else:
            parent.__enter__()
            self.assertTrue(type(parent)._register_borrowed_stream(parent, child))
            with ThreadPoolExecutor(max_workers=1) as executor:
                entry_future = executor.submit(child.__enter__)
                self.assertTrue(entry_started.wait(5))
                self.assertFalse(parent.__exit__(None, None, None))
                self.assertEqual(parent_lease.exits, 1)
                self.assertTrue(object.__getattribute__(
                    child, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                ))
                self.assertTrue(object.__getattribute__(
                    child, "_AuthorizedStreamingResult__context_entering"
                ))
                self.assertFalse(object.__getattribute__(
                    child, "_AuthorizedStreamingResult__released"
                ))
                self.assertIs(
                    object.__getattribute__(
                        child, "_AuthorizedStreamingResult__resource"
                    ),
                    child_stream,
                )
                entry_resume.set()
                with self.assertRaisesRegex(
                    RuntimeError, "streaming response context ended"
                ):
                    entry_future.result(timeout=5)
                self.assertTrue(child_closed.is_set())
                entry_future = None

        self.assertEqual(parent_lease.exits, 1)
        self.assertTrue(child_stream.closed)
        for facade in (parent, child):
            for name in ("resource", "context_manager", "lease"):
                self.assertIsNone(object.__getattribute__(
                    facade, f"_AuthorizedStreamingResult__{name}"
                ))
        self.assertFalse(parent.__exit__(None, None, None))
        self.assertEqual(parent_lease.exits, 1)
        if asynchronous:
            self.assertFalse(asyncio.run(parent.__aexit__(None, None, None)))

        parent = child = facade = parent_context = parent_response = child_stream = None
        gc.collect()
        for name in ("parent", "child", "parent_context", "parent_response", "child_stream"):
            self.assertIsNone(references[name](), name)

    def test_f01_sync_parent_exit_defers_borrowed_child_entry_cleanup(self):
        self._exercise_f01_parent_exit_during_borrowed_child_entry(
            asynchronous=False
        )

    def test_f01_async_parent_exit_defers_borrowed_child_entry_cleanup(self):
        self._exercise_f01_parent_exit_during_borrowed_child_entry(
            asynchronous=True
        )




    def test_f04_real_openai_351_cached_stream_has_one_facade_and_one_owner(self):
        import openai
        from openai._response import APIResponse, ResponseContextManager
        from openai._streaming import Stream

        self.assertEqual(openai.__version__, "3.51.0")
        stream_close_calls = []
        response_close_calls = []
        lease_exits = []
        requests = []
        response_streams = []
        sse = (
            'data: {"id":"chatcmpl-f04","object":"chat.completion.chunk",'
            '"created":1,"model":"model-a","choices":[{"index":0,'
            '"delta":{"content":"one"},"finish_reason":null}]}\\n\\n'
            "data: [DONE]\\n\\n"
        )

        class MockEventStream(httpx.SyncByteStream):
            def __init__(inner_self, content):
                inner_self.content = content
                inner_self.close_calls = 0

            def __iter__(inner_self):
                yield inner_self.content

            def close(inner_self):
                inner_self.close_calls += 1

        def respond(request):
            requests.append(request)
            body_stream = MockEventStream(sse.encode("utf-8"))
            response_streams.append(body_stream)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=body_stream,
            )

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        self.addCleanup(http_client.close)
        factory = lambda endpoint, credential: OpenAI(
            api_key=credential,
            base_url=endpoint,
            http_client=http_client,
            timeout=10,
            max_retries=0,
        )
        http_response_close_calls = []
        original_stream_close = Stream.close
        original_response_close = APIResponse.close
        original_http_response_close = httpx.Response.close
        original_lease_exit = providers._AuthorizedExecutionLease.__exit__

        def count_stream_close(stream):
            stream_close_calls.append(stream)
            return original_stream_close(stream)

        def count_response_close(response):
            response_close_calls.append(response)
            return original_response_close(response)

        def count_http_response_close(response):
            http_response_close_calls.append(response)
            return original_http_response_close(response)

        def count_lease_exit(lease, *exc_info):
            lease_exits.append(lease)
            return original_lease_exit(lease, *exc_info)

        with (
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                side_effect=factory,
            ),
            patch.object(Stream, "close", count_stream_close),
            patch.object(APIResponse, "close", count_response_close),
            patch.object(httpx.Response, "close", count_http_response_close),
            patch.object(
                providers._AuthorizedExecutionLease, "__exit__",
                count_lease_exit,
            ),
        ):
            snapshot = self._snapshot()
            guarded = providers.guard_custom_api_client(snapshot)

            for explicit_close in (False, True):
                with self.subTest(explicit_close=explicit_close):
                    stream_close_calls.clear()
                    response_close_calls.clear()
                    http_response_close_calls.clear()
                    lease_exits.clear()

                    parent = guarded.chat.completions.with_streaming_response.create(
                        model="model-a",
                        messages=[{"role": "user", "content": "cached stream ownership"}],
                        stream=True,
                    )
                    self.assertIsInstance(
                        object.__getattribute__(
                            parent, "_AuthorizedStreamingResult__context_manager"
                        ),
                        ResponseContextManager,
                    )
                    self.assertIs(parent.__enter__(), parent)

                    api_response = object.__getattribute__(
                        parent, "_AuthorizedStreamingResult__resource"
                    )
                    self.assertIsInstance(api_response, APIResponse)
                    body_stream = response_streams[-1]
                    self.assertFalse(api_response.http_response.is_closed)
                    self.assertEqual(body_stream.close_calls, 0)

                    # Reproduce the SDK cache directly: the same default parse
                    # target returns the exact same Stream object both times.
                    sdk_stream_first = api_response.parse()
                    sdk_stream_second = api_response.parse()
                    self.assertIsInstance(sdk_stream_first, Stream)
                    self.assertIs(sdk_stream_first, sdk_stream_second)

                    parser = parent.parse
                    first_facade = parser()
                    first_resource = object.__getattribute__(
                        first_facade, "_AuthorizedStreamingResult__resource"
                    )
                    self.assertIs(first_resource, sdk_stream_first)

                    # The second guarded call reaches APIResponse.parse(), but
                    # must be rejected before a second releasable facade exists.
                    with self.assertRaises(providers.DuplicateCustomAPIStreamError):
                        parser()
                    borrowed = object.__getattribute__(
                        parent, "_AuthorizedStreamingResult__borrowed_streams"
                    )
                    self.assertEqual(len(borrowed), 1)
                    self.assertEqual(stream_close_calls.count(sdk_stream_first), 0)
                    self.assertEqual(
                        response_close_calls.count(api_response), 0
                    )

                    # GC cannot collect a competing owner because none was
                    # published. The sole facade and SDK stream remain usable.
                    parser = None
                    gc.collect()
                    self.assertIs(
                        object.__getattribute__(
                            first_facade, "_AuthorizedStreamingResult__resource"
                        ),
                        sdk_stream_first,
                    )
                    self.assertEqual(stream_close_calls.count(sdk_stream_first), 0)
                    self.assertEqual(
                        response_close_calls.count(api_response), 0
                    )
                    self.assertFalse(api_response.http_response.is_closed)
                    self.assertEqual(body_stream.close_calls, 0)

                    if explicit_close:
                        first_facade.close()
                        # A borrowed child may detach itself, but it does not
                        # own the SDK Stream or the HTTPX response retained by
                        # the parent's ResponseContextManager.
                        self.assertEqual(stream_close_calls.count(sdk_stream_first), 0)
                        self.assertFalse(api_response.http_response.is_closed)
                        self.assertEqual(body_stream.close_calls, 0)
                        with self.assertRaises(RuntimeError):
                            iter(first_facade)
                        # Closing the facade does not clear either parent-side
                        # identity reservation or permit wrapping the cached
                        # Stream/response again.
                        with self.assertRaises(
                            providers.DuplicateCustomAPIStreamError
                        ):
                            parent.parse()
                        self.assertEqual(stream_close_calls.count(sdk_stream_first), 0)
                    else:
                        # The duplicate was rejected; the first facade still
                        # references a live SDK Stream after collection.
                        type(first_facade)._ensure_active(first_facade)
                        self.assertFalse(api_response.http_response.is_closed)
                        self.assertEqual(body_stream.close_calls, 0)
                        self.assertEqual(stream_close_calls.count(sdk_stream_first), 0)

                    self.assertFalse(parent.__exit__(None, None, None))
                    self.assertEqual(
                        response_close_calls.count(api_response),
                        1,
                    )
                    self.assertEqual(
                        http_response_close_calls.count(api_response.http_response),
                        1,
                    )
                    self.assertEqual(body_stream.close_calls, 1)
                    self.assertEqual(len(lease_exits), 1)
                    self.assertEqual(stream_close_calls.count(sdk_stream_first), 0)
                    self.assertTrue(api_response.http_response.is_closed)
                    self.assertIsNone(object.__getattribute__(
                        parent, "_AuthorizedStreamingResult__resource"
                    ))
                    self.assertIsNone(object.__getattribute__(
                        first_facade, "_AuthorizedStreamingResult__resource"
                    ))
                    with self.assertRaises(RuntimeError):
                        iter(first_facade)
                    self.assertEqual(body_stream.close_calls, 1)
                    self.assertEqual(len(lease_exits), 1)

                    parent = first_facade = api_response = None
                    sdk_stream_first = sdk_stream_second = None
                    gc.collect()

        self.assertEqual(len(requests), 2)

    def test_f04_real_openai_351_borrowed_facade_gc_preserves_response_reservation(self):
        import openai
        from openai._response import APIResponse, ResponseContextManager
        from openai._streaming import Stream

        self.assertEqual(openai.__version__, "3.51.0")
        stream_close_calls = []
        api_response_close_calls = []
        http_response_close_calls = []
        lease_exits = []
        requests = []
        body_streams = []
        sse = (
            'data: {"id":"chatcmpl-f04-gc","object":"chat.completion.chunk",'
            '"created":1,"model":"model-a","choices":[{"index":0,'
            '"delta":{"content":"gc"},"finish_reason":null}]}\n\n'
            "data: [DONE]\n\n"
        )

        class MockEventStream(httpx.SyncByteStream):
            def __init__(inner_self, content):
                inner_self.content = content
                inner_self.close_calls = 0

            def __iter__(inner_self):
                yield inner_self.content

            def close(inner_self):
                inner_self.close_calls += 1

        def respond(request):
            requests.append(request)
            body_stream = MockEventStream(sse.encode("utf-8"))
            body_streams.append(body_stream)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=body_stream,
            )

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        self.addCleanup(http_client.close)

        def factory(endpoint, credential):
            return OpenAI(
                api_key=credential,
                base_url=endpoint,
                http_client=http_client,
                timeout=10,
                max_retries=0,
            )

        original_stream_close = Stream.close
        original_api_response_close = APIResponse.close
        original_http_response_close = httpx.Response.close
        original_lease_exit = providers._AuthorizedExecutionLease.__exit__

        def count_stream_close(stream):
            stream_close_calls.append(stream)
            return original_stream_close(stream)

        def count_api_response_close(response):
            api_response_close_calls.append(response)
            return original_api_response_close(response)

        def count_http_response_close(response):
            http_response_close_calls.append(response)
            return original_http_response_close(response)

        def count_lease_exit(lease, *exc_info):
            lease_exits.append(lease)
            return original_lease_exit(lease, *exc_info)

        with (
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                side_effect=factory,
            ),
            patch.object(Stream, "close", count_stream_close),
            patch.object(APIResponse, "close", count_api_response_close),
            patch.object(httpx.Response, "close", count_http_response_close),
            patch.object(
                providers._AuthorizedExecutionLease, "__exit__",
                count_lease_exit,
            ),
        ):
            snapshot = self._snapshot()
            guarded = providers.guard_custom_api_client(snapshot)
            parent = guarded.chat.completions.with_streaming_response.create(
                model="model-a",
                messages=[{"role": "user", "content": "borrowed facade collection"}],
                stream=True,
            )
            self.assertIsInstance(
                object.__getattribute__(
                    parent, "_AuthorizedStreamingResult__context_manager"
                ),
                ResponseContextManager,
            )
            self.assertIs(parent.__enter__(), parent)
            api_response = object.__getattribute__(
                parent, "_AuthorizedStreamingResult__resource"
            )
            body_stream = body_streams[-1]
            facade = parent.parse()
            sdk_stream = object.__getattribute__(
                facade, "_AuthorizedStreamingResult__resource"
            )
            self.assertIsInstance(sdk_stream, Stream)
            self.assertFalse(object.__getattribute__(
                facade, "_AuthorizedStreamingResult__resource_owned"
            ))
            facade_ref = weakref.ref(facade)

            facade = None
            gc.collect()
            self.assertIsNone(facade_ref())
            self.assertEqual(len(object.__getattribute__(
                parent, "_AuthorizedStreamingResult__borrowed_streams"
            )), 0)
            self.assertFalse(api_response.http_response.is_closed)
            self.assertEqual(body_stream.close_calls, 0)
            self.assertEqual(stream_close_calls, [])
            self.assertEqual(api_response_close_calls, [])
            self.assertEqual(http_response_close_calls, [])
            self.assertEqual(lease_exits, [])

            # The response reservation survives facade collection, even though
            # no facade remains in the parent's weak registry.
            with self.assertRaises(providers.DuplicateCustomAPIStreamError):
                parent.parse()
            self.assertEqual(stream_close_calls, [])
            self.assertFalse(api_response.http_response.is_closed)
            self.assertEqual(body_stream.close_calls, 0)

            self.assertFalse(parent.__exit__(None, None, None))
            self.assertEqual(api_response_close_calls, [api_response])
            self.assertEqual(http_response_close_calls, [api_response.http_response])
            self.assertTrue(api_response.http_response.is_closed)
            self.assertEqual(body_stream.close_calls, 1)
            self.assertEqual(stream_close_calls, [])
            self.assertEqual(len(lease_exits), 1)
            self.assertIsNone(object.__getattribute__(
                parent, "_AuthorizedStreamingResult__borrowed_response_ids"
            ))
            self.assertIsNone(object.__getattribute__(
                parent, "_AuthorizedStreamingResult__borrowed_stream_ids"
            ))

            parent = facade = api_response = sdk_stream = None
            gc.collect()
        self.assertEqual(len(requests), 1)

    def test_f04_real_openai_351_borrowed_child_aclose_and_context_exit_do_not_close_stream(self):
        import asyncio
        import openai
        from openai._response import APIResponse
        from openai._streaming import Stream

        self.assertEqual(openai.__version__, "3.51.0")
        stream_close_calls = []
        api_response_close_calls = []
        http_response_close_calls = []
        lease_exits = []
        body_streams = []
        sse = (
            'data: {"id":"chatcmpl-f04-child-close","object":"chat.completion.chunk",'
            '"created":1,"model":"model-a","choices":[{"index":0,'
            '"delta":{"content":"child"},"finish_reason":null}]}\n\n'
            "data: [DONE]\n\n"
        )

        class MockEventStream(httpx.SyncByteStream):
            def __init__(inner_self, content):
                inner_self.content = content
                inner_self.close_calls = 0

            def __iter__(inner_self):
                yield inner_self.content

            def close(inner_self):
                inner_self.close_calls += 1

        def respond(request):
            body_stream = MockEventStream(sse.encode("utf-8"))
            body_streams.append(body_stream)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=body_stream,
            )

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        self.addCleanup(http_client.close)

        def factory(endpoint, credential):
            return OpenAI(
                api_key=credential,
                base_url=endpoint,
                http_client=http_client,
                timeout=10,
                max_retries=0,
            )

        original_stream_close = Stream.close
        original_api_response_close = APIResponse.close
        original_http_response_close = httpx.Response.close
        original_lease_exit = providers._AuthorizedExecutionLease.__exit__

        def count_stream_close(stream):
            stream_close_calls.append(stream)
            return original_stream_close(stream)

        def count_api_response_close(response):
            api_response_close_calls.append(response)
            return original_api_response_close(response)

        def count_http_response_close(response):
            http_response_close_calls.append(response)
            return original_http_response_close(response)

        def count_lease_exit(lease, *exc_info):
            lease_exits.append(lease)
            return original_lease_exit(lease, *exc_info)

        with (
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                side_effect=factory,
            ),
            patch.object(Stream, "close", count_stream_close),
            patch.object(APIResponse, "close", count_api_response_close),
            patch.object(httpx.Response, "close", count_http_response_close),
            patch.object(
                providers._AuthorizedExecutionLease, "__exit__",
                count_lease_exit,
            ),
        ):
            snapshot = self._snapshot()
            guarded = providers.guard_custom_api_client(snapshot)

            for operation in ("aclose", "sync-context", "async-context"):
                with self.subTest(operation=operation):
                    stream_close_calls.clear()
                    api_response_close_calls.clear()
                    http_response_close_calls.clear()
                    lease_exits.clear()
                    parent = guarded.chat.completions.with_streaming_response.create(
                        model="model-a",
                        messages=[{"role": "user", "content": operation}],
                        stream=True,
                    )
                    parent.__enter__()
                    api_response = object.__getattribute__(
                        parent, "_AuthorizedStreamingResult__resource"
                    )
                    body_stream = body_streams[-1]
                    child = parent.parse()
                    sdk_stream = object.__getattribute__(
                        child, "_AuthorizedStreamingResult__resource"
                    )
                    self.assertIsInstance(sdk_stream, Stream)
                    self.assertFalse(object.__getattribute__(
                        child, "_AuthorizedStreamingResult__resource_owned"
                    ))

                    if operation == "aclose":
                        asyncio.run(child.aclose())
                    elif operation == "sync-context":
                        with child as entered_child:
                            self.assertIs(entered_child, child)
                    else:
                        async def use_async_context():
                            async with child as entered_child:
                                self.assertIs(entered_child, child)
                        asyncio.run(use_async_context())

                    self.assertEqual(stream_close_calls, [])
                    self.assertEqual(api_response_close_calls, [])
                    self.assertEqual(http_response_close_calls, [])
                    self.assertFalse(api_response.http_response.is_closed)
                    self.assertEqual(body_stream.close_calls, 0)
                    self.assertEqual(lease_exits, [])

                    self.assertFalse(parent.__exit__(None, None, None))
                    self.assertEqual(api_response_close_calls, [api_response])
                    self.assertEqual(http_response_close_calls, [api_response.http_response])
                    self.assertTrue(api_response.http_response.is_closed)
                    self.assertEqual(body_stream.close_calls, 1)
                    self.assertEqual(stream_close_calls, [])
                    self.assertEqual(len(lease_exits), 1)
                    parent = child = api_response = sdk_stream = None
                    gc.collect()

    def test_f04_real_openai_351_concurrent_parse_deduplicates_shared_response(self):
        import openai
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from openai._response import APIResponse
        from openai._streaming import Stream

        self.assertEqual(openai.__version__, "3.51.0")
        parse_barrier = threading.Barrier(2)
        candidate_lock = threading.Lock()
        stream_candidates = []
        stream_close_calls = []
        api_response_close_calls = []
        http_response_close_calls = []
        lease_exits = []
        body_streams = []
        requests = []
        sse = (
            'data: {"id":"chatcmpl-f04-concurrent","object":"chat.completion.chunk",'
            '"created":1,"model":"model-a","choices":[{"index":0,'
            '"delta":{"content":"concurrent"},"finish_reason":null}]}\n\n'
            "data: [DONE]\n\n"
        )

        class MockEventStream(httpx.SyncByteStream):
            def __init__(inner_self, content):
                inner_self.content = content
                inner_self.close_calls = 0

            def __iter__(inner_self):
                yield inner_self.content

            def close(inner_self):
                inner_self.close_calls += 1

        def respond(request):
            requests.append(request)
            body_stream = MockEventStream(sse.encode("utf-8"))
            body_streams.append(body_stream)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=body_stream,
            )

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        self.addCleanup(http_client.close)

        def factory(endpoint, credential):
            return OpenAI(
                api_key=credential,
                base_url=endpoint,
                http_client=http_client,
                timeout=10,
                max_retries=0,
            )

        original_parse = APIResponse._parse
        original_stream_close = Stream.close
        original_api_response_close = APIResponse.close
        original_http_response_close = httpx.Response.close
        original_lease_exit = providers._AuthorizedExecutionLease.__exit__

        def synchronize_after_cache_miss(response, *args, **kwargs):
            # APIResponse.parse() has already observed an empty parsed cache
            # when it enters _parse. Hold both callers here so each constructs
            # an independent Stream over the same HTTPX response.
            parse_barrier.wait(timeout=5)
            candidate = original_parse(response, *args, **kwargs)
            with candidate_lock:
                stream_candidates.append(candidate)
            return candidate

        def count_stream_close(stream):
            stream_close_calls.append(stream)
            return original_stream_close(stream)

        def count_api_response_close(response):
            api_response_close_calls.append(response)
            return original_api_response_close(response)

        def count_http_response_close(response):
            http_response_close_calls.append(response)
            return original_http_response_close(response)

        def count_lease_exit(lease, *exc_info):
            lease_exits.append(lease)
            return original_lease_exit(lease, *exc_info)

        with (
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                side_effect=factory,
            ),
            patch.object(APIResponse, "_parse", synchronize_after_cache_miss),
            patch.object(Stream, "close", count_stream_close),
            patch.object(APIResponse, "close", count_api_response_close),
            patch.object(httpx.Response, "close", count_http_response_close),
            patch.object(
                providers._AuthorizedExecutionLease, "__exit__",
                count_lease_exit,
            ),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            snapshot = self._snapshot()
            guarded = providers.guard_custom_api_client(snapshot)
            parent = guarded.chat.completions.with_streaming_response.create(
                model="model-a",
                messages=[{"role": "user", "content": "concurrent parser race"}],
                stream=True,
            )
            parent.__enter__()
            api_response = object.__getattribute__(
                parent, "_AuthorizedStreamingResult__resource"
            )
            body_stream = body_streams[-1]
            parser = parent.parse
            futures = [executor.submit(parser), executor.submit(parser)]
            published = []
            rejected = []
            for future in futures:
                try:
                    published.append(future.result(timeout=10))
                except providers.DuplicateCustomAPIStreamError as error:
                    rejected.append(error)
            self.assertEqual(len(stream_candidates), 2)
            self.assertIsNot(stream_candidates[0], stream_candidates[1])
            self.assertIsInstance(stream_candidates[0], Stream)
            self.assertIsInstance(stream_candidates[1], Stream)
            self.assertIs(stream_candidates[0].response, stream_candidates[1].response)
            self.assertIs(stream_candidates[0].response, api_response.http_response)
            self.assertEqual(len(published), 1)
            self.assertEqual(len(rejected), 1)
            winner = object.__getattribute__(
                published[0], "_AuthorizedStreamingResult__resource"
            )
            loser = next(candidate for candidate in stream_candidates if candidate is not winner)
            self.assertIn(winner, stream_candidates)
            self.assertNotIn(loser, stream_close_calls)
            self.assertEqual(stream_close_calls, [])
            self.assertFalse(api_response.http_response.is_closed)
            self.assertEqual(body_stream.close_calls, 0)
            self.assertEqual(api_response_close_calls, [])
            self.assertEqual(http_response_close_calls, [])
            self.assertEqual(lease_exits, [])
            reserved_response_ids = object.__getattribute__(
                parent, "_AuthorizedStreamingResult__borrowed_response_ids"
            )
            self.assertEqual(len(reserved_response_ids), 1)
            self.assertEqual(len(object.__getattribute__(
                parent, "_AuthorizedStreamingResult__borrowed_streams"
            )), 1)

            self.assertFalse(parent.__exit__(None, None, None))
            self.assertEqual(api_response_close_calls, [api_response])
            self.assertEqual(http_response_close_calls, [api_response.http_response])
            self.assertTrue(api_response.http_response.is_closed)
            self.assertEqual(body_stream.close_calls, 1)
            self.assertEqual(stream_close_calls, [])
            self.assertEqual(len(lease_exits), 1)
            parser = published = rejected = winner = loser = None
            parent = api_response = None
            stream_candidates.clear()
            gc.collect()

        self.assertEqual(len(requests), 1)

    def test_f04_real_sdk_context_exit_failure_has_one_parent_cleanup_owner(self):
        import openai
        from openai._response import APIResponse, ResponseContextManager
        from openai._streaming import Stream

        self.assertEqual(openai.__version__, "3.51.0")
        stream_close_calls = []
        response_close_calls = []
        lease_exits = []
        exit_calls = []
        response_streams = []
        sse = (
            'data: {"id":"chatcmpl-f04-exit-failure","object":"chat.completion.chunk",'
            '"created":1,"model":"model-a","choices":[{"index":0,'
            '"delta":{"content":"one"},"finish_reason":null}]}\n\n'
            "data: [DONE]\n\n"
        )

        class MockEventStream(httpx.SyncByteStream):
            def __init__(inner_self, content):
                inner_self.content = content
                inner_self.close_calls = 0

            def __iter__(inner_self):
                yield inner_self.content

            def close(inner_self):
                inner_self.close_calls += 1

        def respond(request):
            body_stream = MockEventStream(sse.encode("utf-8"))
            response_streams.append(body_stream)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=body_stream,
            )

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        self.addCleanup(http_client.close)
        factory = lambda endpoint, credential: OpenAI(
            api_key=credential,
            base_url=endpoint,
            http_client=http_client,
            timeout=10,
            max_retries=0,
        )
        original_stream_close = Stream.close
        original_response_close = APIResponse.close
        original_lease_exit = providers._AuthorizedExecutionLease.__exit__

        def count_stream_close(stream):
            stream_close_calls.append(stream)
            return original_stream_close(stream)

        def count_response_close(response):
            response_close_calls.append(response)
            return original_response_close(response)

        def count_lease_exit(lease, *exc_info):
            lease_exits.append(lease)
            return original_lease_exit(lease, *exc_info)

        def fail_sdk_context_exit(manager, *_exc_info):
            exit_calls.append(manager)
            raise RuntimeError("intentional SDK response-context exit failure")

        with (
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                side_effect=factory,
            ),
            patch.object(Stream, "close", count_stream_close),
            patch.object(APIResponse, "close", count_response_close),
            patch.object(
                providers._AuthorizedExecutionLease, "__exit__",
                count_lease_exit,
            ),
        ):
            snapshot = self._snapshot()
            guarded = providers.guard_custom_api_client(snapshot)
            parent = guarded.chat.completions.with_streaming_response.create(
                model="model-a",
                messages=[{"role": "user", "content": "parent owns shared response"}],
                stream=True,
            )
            manager = object.__getattribute__(
                parent, "_AuthorizedStreamingResult__context_manager"
            )
            self.assertIsInstance(manager, ResponseContextManager)
            self.assertIs(parent.__enter__(), parent)
            api_response = object.__getattribute__(
                parent, "_AuthorizedStreamingResult__resource"
            )
            body_stream = response_streams[-1]
            sdk_stream = api_response.parse()
            self.assertIsInstance(sdk_stream, Stream)
            self.assertIs(sdk_stream, api_response.parse())

            child = parent.parse()
            self.assertIs(
                object.__getattribute__(
                    child, "_AuthorizedStreamingResult__resource"
                ),
                sdk_stream,
            )
            with self.assertRaises(providers.DuplicateCustomAPIStreamError):
                parent.parse()

            with patch.object(
                ResponseContextManager, "__exit__", fail_sdk_context_exit
            ):
                with self.assertRaises(providers.CustomAPIRequestError) as raised:
                    parent.__exit__(None, None, None)
            self.assertEqual(raised.exception.sdk_error_type, "RuntimeError")
            self.assertEqual(exit_calls, [manager])
            self.assertEqual(stream_close_calls.count(sdk_stream), 0)
            self.assertEqual(response_close_calls.count(api_response), 1)
            self.assertEqual(body_stream.close_calls, 1)
            self.assertTrue(api_response.http_response.is_closed)
            self.assertEqual(len(lease_exits), 1)

            for facade in (parent, child):
                for name in ("resource", "context_manager", "lease"):
                    self.assertIsNone(object.__getattribute__(
                        facade, f"_AuthorizedStreamingResult__{name}"
                    ))
            self.assertFalse(parent.__exit__(None, None, None))
            self.assertFalse(child.__exit__(None, None, None))
            self.assertEqual(stream_close_calls.count(sdk_stream), 0)
            self.assertEqual(response_close_calls.count(api_response), 1)
            self.assertEqual(body_stream.close_calls, 1)
            self.assertEqual(len(lease_exits), 1)

            parent = child = manager = api_response = sdk_stream = None
            gc.collect()

    def _exercise_f01_invalidation_before_borrowed_child_entry(self, *, asynchronous):
        references = {}

        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class ParentResponse:
            def __init__(inner_self):
                inner_self.close_calls = 0

            def close(inner_self):
                inner_self.close_calls += 1

            async def aclose(inner_self):
                inner_self.close()

        class ParentContext:
            def __init__(inner_self, response):
                inner_self.response = response
                inner_self.exit_calls = 0
                references["manager"] = weakref.ref(inner_self)

            def __enter__(inner_self):
                return inner_self.response

            def __exit__(inner_self, *_exc_info):
                inner_self.exit_calls += 1
                response = inner_self.response
                inner_self.response = None
                response.close()
                return False

            async def __aenter__(inner_self):
                return inner_self.response

            async def __aexit__(inner_self, *_exc_info):
                inner_self.exit_calls += 1
                response = inner_self.response
                inner_self.response = None
                await response.aclose()
                return False

        class BorrowedStream:
            def __init__(inner_self):
                inner_self.enter_calls = 0
                inner_self.close_calls = 0

            def __enter__(inner_self):
                inner_self.enter_calls += 1
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.close()
                return False

            async def __aenter__(inner_self):
                inner_self.enter_calls += 1
                return inner_self

            async def __aexit__(inner_self, *_exc_info):
                inner_self.close()
                return False

            def close(inner_self):
                inner_self.close_calls += 1

            async def aclose(inner_self):
                inner_self.close()

        parent_response = ParentResponse()
        parent_context = ParentContext(parent_response)
        lease = CountingLease()
        lease.__enter__()
        parent = providers._AuthorizedStreamingResult(
            parent_context, lease, context_managed=True
        )
        child_stream = BorrowedStream()
        child = providers._AuthorizedStreamingResult(
            child_stream, providers._NoOpProviderLease(parent)
        )
        references.update({
            "parent": weakref.ref(parent),
            "child": weakref.ref(child),
            "response": weakref.ref(parent_response),
            "stream": weakref.ref(child_stream),
        })

        if asynchronous:
            async def exercise():
                await parent.__aenter__()
                self.assertTrue(type(parent)._register_borrowed_stream(parent, child))
                # Complete invalidation before the child even attempts entry.
                self.assertFalse(await parent.__aexit__(None, None, None))
                with self.assertRaisesRegex(
                    RuntimeError, "cannot be entered more than once"
                ):
                    await child.__aenter__()
            asyncio.run(exercise())
        else:
            parent.__enter__()
            self.assertTrue(type(parent)._register_borrowed_stream(parent, child))
            self.assertFalse(parent.__exit__(None, None, None))
            with self.assertRaisesRegex(
                RuntimeError, "cannot be entered more than once"
            ):
                child.__enter__()

        self.assertEqual(child_stream.enter_calls, 0)
        self.assertEqual(child_stream.close_calls, 1)
        self.assertEqual(lease.exits, 1)
        self.assertEqual(parent_context.exit_calls, 1)
        self.assertTrue(object.__getattribute__(
            child, "_AuthorizedStreamingResult__released"
        ))
        for name in ("resource", "context_manager", "lease"):
            self.assertIsNone(object.__getattribute__(
                child, f"_AuthorizedStreamingResult__{name}"
            ))

        if asynchronous:
            self.assertFalse(asyncio.run(parent.__aexit__(None, None, None)))
        else:
            self.assertFalse(parent.__exit__(None, None, None))
        self.assertEqual(child_stream.enter_calls, 0)
        self.assertEqual(child_stream.close_calls, 1)
        self.assertEqual(lease.exits, 1)

        parent = child = parent_context = parent_response = child_stream = None
        gc.collect()
        for name in ("parent", "child", "manager", "response", "stream"):
            self.assertIsNone(references[name]())


    def _exercise_f05_borrowed_child_entry_race(self, *, asynchronous):
        import asyncio
        import threading
        import httpx
        import openai
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        from openai._response import APIResponse, ResponseContextManager
        from openai._streaming import Stream

        self.assertEqual(openai.__version__, "3.51.0")

        active_check_succeeded = threading.Event()
        resume_child_entry = threading.Event()
        api_response_close_started = threading.Event()
        resume_parent_cleanup = threading.Event()

        child_holder = {"child": None}
        stream_close_calls = []
        api_response_close_calls = []
        http_response_close_calls = []
        execution_lease_exits = []
        noop_lease_exits = []
        response_streams = []

        sse = (
            'data: {"id":"chatcmpl-f05","object":"chat.completion.chunk",'
            '"created":1,"model":"model-a","choices":[{"index":0,'
            '"delta":{"content":"f05"},"finish_reason":null}]}\n\n'
            "data: [DONE]\n\n"
        )

        class MockEventStream(httpx.SyncByteStream):
            def __init__(inner_self, content):
                inner_self.content = content
                inner_self.close_calls = 0

            def __iter__(inner_self):
                yield inner_self.content

            def close(inner_self):
                inner_self.close_calls += 1

        def respond(request):
            body_stream = MockEventStream(sse.encode("utf-8"))
            response_streams.append(body_stream)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=body_stream,
            )

        http_client = httpx.Client(
            transport=httpx.MockTransport(respond)
        )
        self.addCleanup(http_client.close)

        def factory(endpoint, credential):
            return openai.OpenAI(
                api_key=credential,
                base_url=endpoint,
                http_client=http_client,
                timeout=10,
                max_retries=0,
            )

        original_ensure_active = (
            providers._AuthorizedStreamingResult._ensure_active
        )
        original_stream_close = Stream.close
        original_api_response_close = APIResponse.close
        original_http_response_close = httpx.Response.close
        original_execution_exit = providers._AuthorizedExecutionLease.__exit__
        original_noop_exit = providers._NoOpProviderLease.__exit__

        def pause_after_active_check(instance):
            result = original_ensure_active(instance)

            # parent.parse() also calls _ensure_active. Only pause after
            # the actual borrowed child has been constructed.
            if instance is child_holder["child"]:
                active_check_succeeded.set()
                if not resume_child_entry.wait(10):
                    raise TimeoutError(
                        "F-05 child-entry synchronization timed out"
                    )

            return result

        def count_stream_close(stream):
            stream_close_calls.append(stream)
            return original_stream_close(stream)

        def controlled_api_response_close(response):
            api_response_close_started.set()
            if not resume_parent_cleanup.wait(10):
                raise TimeoutError(
                    "F-05 parent-cleanup synchronization timed out"
                )
            api_response_close_calls.append(response)
            return original_api_response_close(response)

        def count_http_response_close(response):
            http_response_close_calls.append(response)
            return original_http_response_close(response)

        def count_execution_exit(lease, *exc_info):
            execution_lease_exits.append(lease)
            return original_execution_exit(lease, *exc_info)

        def count_noop_exit(lease, *exc_info):
            noop_lease_exits.append(lease)
            return original_noop_exit(lease, *exc_info)

        entry_result = None
        entry_error = None

        with (
            patch.object(
                providers,
                "_custom_api_client_from_snapshot",
                side_effect=factory,
            ),
            patch.object(
                providers._AuthorizedStreamingResult,
                "_ensure_active",
                pause_after_active_check,
            ),
            patch.object(Stream, "close", count_stream_close),
            patch.object(
                APIResponse, "close", controlled_api_response_close
            ),
            patch.object(
                httpx.Response, "close", count_http_response_close
            ),
            patch.object(
                providers._AuthorizedExecutionLease,
                "__exit__",
                count_execution_exit,
            ),
            patch.object(
                providers._NoOpProviderLease,
                "__exit__",
                count_noop_exit,
            ),
        ):
            guarded = providers.guard_custom_api_client(self._snapshot())

            parent = guarded.chat.completions.with_streaming_response.create(
                model="model-a",
                messages=[{"role": "user", "content": "F-05 entry race"}],
                stream=True,
            )

            self.assertIsInstance(
                object.__getattribute__(
                    parent,
                    "_AuthorizedStreamingResult__context_manager",
                ),
                ResponseContextManager,
            )

            self.assertIs(parent.__enter__(), parent)

            api_response = object.__getattribute__(
                parent, "_AuthorizedStreamingResult__resource"
            )
            self.assertIsInstance(api_response, APIResponse)

            body_stream = response_streams[-1]
            child = parent.parse()
            child_holder["child"] = child

            sdk_stream = object.__getattribute__(
                child, "_AuthorizedStreamingResult__resource"
            )
            borrowed_lease = object.__getattribute__(
                child, "_AuthorizedStreamingResult__lease"
            )

            self.assertIsInstance(sdk_stream, Stream)
            self.assertIsNotNone(borrowed_lease)
            self.assertFalse(object.__getattribute__(
                child, "_AuthorizedStreamingResult__resource_owned"
            ))
            self.assertFalse(object.__getattribute__(
                child, "_AuthorizedStreamingResult__context_entered"
            ))
            self.assertFalse(api_response.http_response.is_closed)
            self.assertEqual(body_stream.close_calls, 0)

            def enter_child():
                if asynchronous:
                    return asyncio.run(child.__aenter__())
                return child.__enter__()

            with ThreadPoolExecutor(max_workers=2) as executor:
                entry_future = executor.submit(enter_child)
                parent_exit_future = None

                try:
                    self.assertTrue(
                        active_check_succeeded.wait(5),
                        "Child preliminary active check did not complete",
                    )

                    # Perform actual parent context invalidation on another
                    # thread while child entry is paused after its check.
                    parent_exit_future = executor.submit(
                        parent.__exit__, None, None, None
                    )

                    self.assertTrue(
                        api_response_close_started.wait(5),
                        "Parent SDK response cleanup did not reach its gate",
                    )

                    self.assertTrue(object.__getattribute__(
                        parent,
                        "_AuthorizedStreamingResult__borrowed_context_invalidated",
                    ))

                    self.assertFalse(object.__getattribute__(
                        parent,
                        "_AuthorizedStreamingResult__released",
                    ))

                    # The parent has invalidated its lease but has not yet
                    # closed the response or invalidated its child registry.
                    self.assertFalse(api_response.http_response.is_closed)
                    self.assertEqual(stream_close_calls, [])
                    self.assertEqual(api_response_close_calls, [])
                    self.assertEqual(http_response_close_calls, [])
                    self.assertEqual(body_stream.close_calls, 0)
                    self.assertEqual(noop_lease_exits, [])
                    self.assertEqual(execution_lease_exits, [])

                    resume_child_entry.set()

                    try:
                        entry_result = entry_future.result(timeout=5)
                    except RuntimeError as error:
                        entry_error = error

                finally:
                    resume_child_entry.set()
                    resume_parent_cleanup.set()

                self.assertIsNotNone(parent_exit_future)
                parent_exit_result = parent_exit_future.result(timeout=10)

            self.assertFalse(parent_exit_result)

            # The original implementation incorrectly returns the child.
            self.assertIsNone(
                entry_result,
                "F-05: borrowed child entered successfully after parent invalidation",
            )
            self.assertIsInstance(
                entry_error,
                RuntimeError,
                "F-05: child entry did not reject the invalidated parent lease",
            )
            self.assertIn(
                "streaming response context has ended",
                str(entry_error),
            )

            self.assertTrue(object.__getattribute__(
                parent,
                "_AuthorizedStreamingResult__borrowed_context_invalidated",
            ))
            self.assertTrue(object.__getattribute__(
                child,
                "_AuthorizedStreamingResult__borrowed_context_invalidated",
            ))
            self.assertTrue(object.__getattribute__(
                child,
                "_AuthorizedStreamingResult__resource_closed",
            ))
            self.assertTrue(object.__getattribute__(
                child,
                "_AuthorizedStreamingResult__released",
            ))
            self.assertFalse(object.__getattribute__(
                child,
                "_AuthorizedStreamingResult__context_entered",
            ))

            # Child cleanup must not close its borrowed SDK Stream.
            self.assertEqual(stream_close_calls, [])

            # The borrowed no-op lease is released exactly once.
            self.assertEqual(noop_lease_exits, [borrowed_lease])

            # Parent cleanup alone closes APIResponse and HTTPX response.
            self.assertEqual(api_response_close_calls, [api_response])
            self.assertEqual(
                http_response_close_calls,
                [api_response.http_response],
            )
            self.assertEqual(body_stream.close_calls, 1)
            self.assertTrue(api_response.http_response.is_closed)

            # The parent execution lease is released exactly once.
            self.assertEqual(len(execution_lease_exits), 1)
            self.assertIsNone(object.__getattribute__(
                parent, "_AuthorizedStreamingResult__lease"
            ))
            self.assertIsNone(object.__getattribute__(
                child, "_AuthorizedStreamingResult__lease"
            ))
            self.assertIsNone(object.__getattribute__(
                parent, "_AuthorizedStreamingResult__resource"
            ))
            self.assertIsNone(object.__getattribute__(
                child, "_AuthorizedStreamingResult__resource"
            ))
            self.assertTrue(object.__getattribute__(
                parent, "_AuthorizedStreamingResult__resource_closed"
            ))

            parent = child = api_response = sdk_stream = None

    def test_f05_sync_invalidation_between_active_check_and_child_entry(self):
        self._exercise_f05_borrowed_child_entry_race(asynchronous=False)

    def test_f05_async_invalidation_between_active_check_and_child_entry(self):
        self._exercise_f05_borrowed_child_entry_race(asynchronous=True)

    def test_f01_sync_invalidation_first_rejects_borrowed_child_entry(self):
        self._exercise_f01_invalidation_before_borrowed_child_entry(
            asynchronous=False
        )

    def test_f01_async_invalidation_first_rejects_borrowed_child_entry(self):
        self._exercise_f01_invalidation_before_borrowed_child_entry(
            asynchronous=True
        )

    def _exercise_f01_failed_child_entry_rejects_concurrent_reentry(self, *, asynchronous):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        entry_started = threading.Event()
        entry_resume = threading.Event()

        class CountingLease:
            def __init__(inner_self):
                inner_self.exits = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *_exc_info):
                inner_self.exits += 1
                return False

        class ParentResponse:
            def __init__(inner_self):
                inner_self.close_calls = 0

            def close(inner_self):
                inner_self.close_calls += 1

            async def aclose(inner_self):
                inner_self.close()

        class ParentContext:
            def __init__(inner_self, response):
                inner_self.response = response
                inner_self.exit_calls = 0

            def __enter__(inner_self):
                return inner_self.response

            def __exit__(inner_self, *_exc_info):
                inner_self.exit_calls += 1
                response = inner_self.response
                inner_self.response = None
                response.close()
                return False

            async def __aenter__(inner_self):
                return inner_self.response

            async def __aexit__(inner_self, *_exc_info):
                inner_self.exit_calls += 1
                response = inner_self.response
                inner_self.response = None
                await response.aclose()
                return False

        class FailingBorrowedStream:
            def __init__(inner_self):
                inner_self.enter_calls = 0
                inner_self.close_calls = 0

            def __enter__(inner_self):
                inner_self.enter_calls += 1
                entry_started.set()
                if not entry_resume.wait(5):
                    raise TimeoutError("borrowed stream entry synchronization timed out")
                raise RuntimeError("intentional borrowed stream entry failure")

            async def __aenter__(inner_self):
                inner_self.enter_calls += 1
                entry_started.set()
                if not await asyncio.to_thread(entry_resume.wait, 5):
                    raise TimeoutError("borrowed async stream entry synchronization timed out")
                raise RuntimeError("intentional borrowed async stream entry failure")

            def close(inner_self):
                inner_self.close_calls += 1

            async def aclose(inner_self):
                inner_self.close()

        parent_response = ParentResponse()
        parent_context = ParentContext(parent_response)
        lease = CountingLease()
        lease.__enter__()
        parent = providers._AuthorizedStreamingResult(
            parent_context, lease, context_managed=True
        )
        stream = FailingBorrowedStream()
        child = providers._AuthorizedStreamingResult(
            stream, providers._NoOpProviderLease(parent)
        )
        if asynchronous:
            async def exercise():
                await parent.__aenter__()
                self.assertTrue(type(parent)._register_borrowed_stream(parent, child))
                first_entry = asyncio.create_task(child.__aenter__())
                self.assertTrue(await asyncio.to_thread(entry_started.wait, 5))
                self.assertEqual(stream.enter_calls, 1)
                self.assertEqual(stream.close_calls, 0)
                self.assertEqual(lease.exits, 0)
                with self.assertRaisesRegex(
                    RuntimeError, "cannot be entered more than once"
                ):
                    await child.__aenter__()
                self.assertEqual(stream.enter_calls, 1)
                self.assertEqual(stream.close_calls, 0)
                entry_resume.set()
                with self.assertRaises(providers.CustomAPIRequestError) as raised:
                    await first_entry
                self.assertEqual(raised.exception.sdk_error_type, "RuntimeError")
            asyncio.run(exercise())
        else:
            parent.__enter__()
            self.assertTrue(type(parent)._register_borrowed_stream(parent, child))
            with ThreadPoolExecutor(max_workers=1) as executor:
                first_entry = executor.submit(child.__enter__)
                self.assertTrue(entry_started.wait(5))
                self.assertEqual(stream.enter_calls, 1)
                self.assertEqual(stream.close_calls, 0)
                self.assertEqual(lease.exits, 0)
                with self.assertRaisesRegex(
                    RuntimeError, "cannot be entered more than once"
                ):
                    child.__enter__()
                self.assertEqual(stream.enter_calls, 1)
                self.assertEqual(stream.close_calls, 0)
                entry_resume.set()
                with self.assertRaises(providers.CustomAPIRequestError) as raised:
                    first_entry.result(timeout=5)
                self.assertEqual(raised.exception.sdk_error_type, "RuntimeError")
                first_entry = None

        self.assertEqual(stream.enter_calls, 1)
        self.assertEqual(stream.close_calls, 1)
        self.assertTrue(object.__getattribute__(
            child, "_AuthorizedStreamingResult__released"
        ))
        for name in ("resource", "context_manager", "lease"):
            self.assertIsNone(object.__getattribute__(
                child, f"_AuthorizedStreamingResult__{name}"
            ))
        # Failed child entry releases only its borrowed stream. The parent
        # execution lease remains live until the parent context exits.
        self.assertEqual(lease.exits, 0)
        if asynchronous:
            self.assertFalse(asyncio.run(parent.__aexit__(None, None, None)))
        else:
            self.assertFalse(parent.__exit__(None, None, None))
        self.assertEqual(stream.close_calls, 1)
        self.assertEqual(lease.exits, 1)
        self.assertEqual(parent_context.exit_calls, 1)

        parent = child = parent_context = parent_response = stream = None
        gc.collect()

    def test_f01_sync_failed_child_entry_rejects_concurrent_reentry(self):
        self._exercise_f01_failed_child_entry_rejects_concurrent_reentry(
            asynchronous=False
        )

    def test_f01_async_failed_child_entry_rejects_concurrent_reentry(self):
        self._exercise_f01_failed_child_entry_rejects_concurrent_reentry(
            asynchronous=True
        )

if __name__ == "__main__":
    unittest.main()
