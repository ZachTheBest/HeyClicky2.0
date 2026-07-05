import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from clicky.agent import Agent
from clicky.llm import GeminiClient, Message, MockClient
from clicky.models import AgentRecord, AgentStatus
from clicky.store import Store
from clicky.tools import ToolError, Toolbox
from clicky.transport import tcp_port


class ToolboxTests(unittest.TestCase):
    def test_file_round_trip_and_escape_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Toolbox(Path(tmp))
            tools.call("write_file", {"path": "nested/hello.txt", "content": "hello"})
            self.assertEqual(
                tools.call("read_file", {"path": "nested/hello.txt"}).output,
                "hello",
            )
            with self.assertRaises(ToolError):
                tools.call("read_file", {"path": "../outside.txt"})


class AgentTests(unittest.TestCase):
    def test_mock_coder_completes_and_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = AgentRecord(id="agt_test", role="coder", task="make a demo")
            record.workdir = tmp
            result = Agent(record, MockClient()).run()
            self.assertEqual(result.status, AgentStatus.DONE)
            self.assertEqual(result.steps, 2)
            self.assertTrue((Path(tmp) / "main.py").exists())


class GeminiClientTests(unittest.TestCase):
    def test_parses_function_call_without_network(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return (
                    b'{"candidates":[{"content":{"parts":[{"text":"Working."},'
                    b'{"functionCall":{"id":"call-1","name":"finish",'
                    b'"args":{"summary":"done"}},"thoughtSignature":"signed"}]}}]}'
                )

        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}, clear=False):
            client = GeminiClient()
        with patch("urllib.request.urlopen", return_value=Response()):
            result = client.complete([Message(role="user", content="test")], [])
        self.assertEqual(result.text, "Working.")
        self.assertEqual(result.tool_calls[0].name, "finish")
        self.assertEqual(result.tool_calls[0].arguments, {"summary": "done"})
        self.assertEqual(result.tool_calls[0].thought_signature, "signed")


class StoreTests(unittest.TestCase):
    def test_reconcile_interrupted_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            store = Store(path)
            record = AgentRecord(id="agt_test", role="general", task="test")
            record.set_status(AgentStatus.RUNNING)
            store.put(record)
            store.save()

            restored = Store(path)
            self.assertEqual(restored.reconcile_interrupted(), 1)
            self.assertEqual(restored.get("agt_test").status, AgentStatus.STOPPED)
            self.assertIn("daemon restarted", restored.get("agt_test").log[-1].text)


class TransportTests(unittest.TestCase):
    def test_rejects_invalid_tcp_port(self):
        with patch.dict("os.environ", {"CLICKY_PORT": "not-a-port"}):
            with self.assertRaises(RuntimeError):
                tcp_port()

    def test_accepts_configured_tcp_port(self):
        with patch.dict("os.environ", {"CLICKY_PORT": "9876"}):
            self.assertEqual(tcp_port(), 9876)


if __name__ == "__main__":
    unittest.main()
