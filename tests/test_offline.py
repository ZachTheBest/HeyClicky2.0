import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from clicky.agent import Agent, VALID_ROLES
from clicky.llm import Completion, GeminiClient, LLMClient, Message, MockClient, ToolCall
from clicky.models import AgentRecord, AgentStatus
from clicky.orchestrator import Orchestrator
from clicky.store import Store
from clicky.tools import ToolError, Toolbox, tool_specs
from clicky.transport import description, tcp_host, tcp_port, uses_unix_socket
from clicky.voice import VoiceCommand, parse_command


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

    def test_planner_role_excludes_shell_and_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Toolbox(Path(tmp), role="planner")
            self.assertNotIn("run_shell", tools.names())
            self.assertNotIn("write_file", tools.names())
            with self.assertRaises(ToolError):
                tools.call("run_shell", {"command": "echo hi"})

    def test_shell_disabled_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Toolbox(Path(tmp), role="coder")
            with patch.dict("os.environ", {}, clear=True):
                tools = Toolbox(Path(tmp), role="coder")
                with self.assertRaises(ToolError) as ctx:
                    tools.call("run_shell", {"command": "echo hi"})
                self.assertIn("disabled", str(ctx.exception).lower())

    def test_shell_enabled_with_env_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"CLICKY_ALLOW_SHELL": "1"}, clear=True):
                tools = Toolbox(Path(tmp), role="coder")
                result = tools.call("run_shell", {"command": "echo hello"})
                self.assertIn("hello", result.output)
                self.assertIn("exit=0", result.output)

    def test_role_tool_specs(self):
        planner_names = {s.name for s in tool_specs("planner")}
        self.assertEqual(planner_names, {"read_file", "list_dir", "save_plan", "finish"})
        coder_names = {s.name for s in tool_specs("coder")}
        self.assertIn("run_shell", coder_names)
        self.assertNotIn("save_plan", coder_names)


class AgentTests(unittest.TestCase):
    def test_mock_coder_completes_and_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = AgentRecord(id="agt_test", role="coder", task="make a demo")
            record.workdir = tmp
            result = Agent(record, MockClient()).run()
            self.assertEqual(result.status, AgentStatus.DONE)
            self.assertEqual(result.steps, 2)
            self.assertTrue((Path(tmp) / "main.py").exists())

    def test_text_only_response_prompts_for_finish(self):
        class TextThenFinishClient(LLMClient):
            name = "test"

            def __init__(self) -> None:
                self._calls = 0

            def complete(self, messages: list[Message], tools) -> Completion:
                self._calls += 1
                if self._calls == 1:
                    return Completion(text="I think I'm done.", tool_calls=[])
                return Completion(
                    text="Finishing.",
                    tool_calls=[ToolCall(id="t1", name="finish", arguments={"summary": "done"})],
                )

        with tempfile.TemporaryDirectory() as tmp:
            record = AgentRecord(id="agt_test", role="general", task="say hi", max_steps=4)
            record.workdir = tmp
            result = Agent(record, TextThenFinishClient()).run()
            self.assertEqual(result.status, AgentStatus.DONE)
            self.assertEqual(result.result, "done")
            self.assertEqual(result.steps, 2)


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
    def test_tcp_host_is_loopback(self):
        self.assertEqual(tcp_host(), "127.0.0.1")

    def test_default_port(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(tcp_port(), 8766)

    def test_invalid_port_raises(self):
        with patch.dict("os.environ", {"CLICKY_PORT": "not-a-port"}, clear=True):
            with self.assertRaises(RuntimeError):
                tcp_port()

    def test_description_matches_platform(self):
        detail = description()
        if uses_unix_socket():
            self.assertTrue(detail.startswith("unix:"))
        else:
            self.assertTrue(detail.startswith("tcp:127.0.0.1:"))


class OrchestratorTests(unittest.TestCase):
    def test_rejects_unknown_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "state.json")
            orch = Orchestrator(store=store, llm=MockClient())
            with self.assertRaises(ValueError):
                orch.spawn("task", role="hacker")
            self.assertEqual(orch.list(), [])

    def test_valid_roles_match_cli(self):
        self.assertEqual(VALID_ROLES, frozenset({"coder", "planner", "general"}))


class VoiceCommandTests(unittest.TestCase):
    def test_requires_wake_word(self):
        self.assertIsNone(parse_command("start an agent to write tests"))

    def test_parses_role_and_task(self):
        self.assertEqual(
            parse_command("Hey Clicky, start a coder agent to write tests"),
            VoiceCommand("spawn", "write tests", "coder"),
        )

    def test_parses_dashboard_commands(self):
        self.assertEqual(parse_command("Clicky list agents"), VoiceCommand("list"))
        self.assertEqual(
            parse_command("Clicky stop agent agt_1234"),
            VoiceCommand("stop", "agt_1234"),
        )

    def test_standalone_wake_word_can_prefix_followup(self):
        self.assertEqual(parse_command("Clicky"), VoiceCommand("await_command"))
        self.assertEqual(
            parse_command("Clicky start a planner to design the API"),
            VoiceCommand("spawn", "design the api", "planner"),
        )


if __name__ == "__main__":
    unittest.main()
