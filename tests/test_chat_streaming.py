import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from chat_streaming import stream_chat_completion


def chunk(delta=None, *, usage=None, choices=True):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(delta=delta)
        ] if choices else [],
        usage=usage,
    )


class ChatStreamingTests(unittest.TestCase):

    def test_content_is_yielded_before_complete_event(self):
        stream = [
            chunk(SimpleNamespace(content="Hel", tool_calls=None)),
            chunk(SimpleNamespace(content="lo", tool_calls=None)),
            chunk(usage=SimpleNamespace(prompt_tokens=4, completion_tokens=2), choices=False),
        ]
        client = SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=Mock(return_value=iter(stream)))
        ))

        events = list(stream_chat_completion(
            client,
            {"model": "test-model", "messages": []},
            include_usage=True,
        ))

        self.assertEqual(events[0], ("content", "Hel"))
        self.assertEqual(events[1], ("content", "lo"))
        self.assertEqual(events[-1][0], "complete")
        completion = events[-1][1]
        self.assertEqual(completion.choices[0].message.content, "Hello")
        self.assertEqual(completion.usage.prompt_tokens, 4)
        self.assertEqual(completion.usage.completion_tokens, 2)
        args = client.chat.completions.create.call_args.kwargs
        self.assertTrue(args["stream"])
        self.assertEqual(args["stream_options"], {"include_usage": True})

    def test_provider_response_headers_survive_stream_assembly(self):
        stream = Mock()
        stream.__iter__ = Mock(return_value=iter([
            chunk(SimpleNamespace(content="OK", tool_calls=None))
        ]))
        stream.response = SimpleNamespace(headers={
            "x-ratelimit-limit-requests": "100",
            "x-ratelimit-remaining-requests": "97",
        })
        client = SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=Mock(return_value=stream))
        ))

        events = list(stream_chat_completion(
            client, {"model": "test-model", "messages": []}
        ))
        self.assertEqual(
            events[-1][1].headers,
            {
                "x-ratelimit-limit-requests": "100",
                "x-ratelimit-remaining-requests": "97",
            },
        )

    def test_tool_call_fragments_are_reassembled_by_index(self):
        fragments = [
            SimpleNamespace(
                index=0,
                id="call_1",
                type="function",
                function=SimpleNamespace(name="get_", arguments='{"city"'),
            ),
            SimpleNamespace(
                index=0,
                id=None,
                type=None,
                function=SimpleNamespace(name="weather", arguments=':"Victoria"}'),
            ),
        ]
        stream = [
            chunk(SimpleNamespace(content=None, tool_calls=[fragments[0]])),
            chunk(SimpleNamespace(content=None, tool_calls=[fragments[1]])),
        ]
        client = SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=Mock(return_value=iter(stream)))
        ))

        events = list(stream_chat_completion(
            client, {"model": "test-model", "messages": []}
        ))
        completion = events[-1][1]
        call = completion.choices[0].message.tool_calls[0]
        self.assertEqual(call.id, "call_1")
        self.assertEqual(call.function.name, "get_weather")
        self.assertEqual(call.function.arguments, '{"city":"Victoria"}')
        self.assertEqual(
            completion.choices[0].message.model_dump(),
            {
                "role": "assistant",
                "tool_calls": [{
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "get_weather",
                        "arguments": '{"city":"Victoria"}',
                    },
                }],
            },
        )

    def test_stream_is_closed_after_consumption(self):
        stream = Mock()
        stream.__iter__ = Mock(return_value=iter([]))
        client = SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=Mock(return_value=stream))
        ))

        list(stream_chat_completion(
            client, {"model": "test-model", "messages": []}
        ))
        stream.close.assert_called_once()

    def test_incomplete_tool_call_fails_closed(self):
        partial = SimpleNamespace(
            index=0,
            id="call_1",
            type="function",
            function=SimpleNamespace(name=None, arguments="{"),
        )
        client = SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=Mock(return_value=iter([
                chunk(SimpleNamespace(content=None, tool_calls=[partial]))
            ])))
        ))

        with self.assertRaisesRegex(ValueError, "incomplete streamed tool call"):
            list(stream_chat_completion(
                client, {"model": "test-model", "messages": []}
            ))


if __name__ == "__main__":
    unittest.main()
