"""Voice command parsing and optional microphone control for Clicky."""

from __future__ import annotations

import re
import subprocess
import threading
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class VoiceCommand:
    action: str
    value: str = ""
    role: str = "general"


def parse_command(text: str, wake_word: str = "clicky") -> VoiceCommand | None:
    """Turn a spoken phrase into a small, safe dashboard command."""
    phrase = " ".join(text.lower().strip().split())
    wake = wake_word.lower().strip()
    if wake:
        match = re.search(rf"\b{re.escape(wake)}\b[\s,;:!-]*(.*)", phrase)
        if not match:
            return None
        phrase = match.group(1).strip()
    if not phrase:
        return VoiceCommand("await_command")
    if phrase in {"stop listening", "voice off", "disable voice", "go to sleep"}:
        return VoiceCommand("voice_off")
    if phrase in {"list", "list agents", "show agents", "status", "agent status"}:
        return VoiceCommand("list")
    stop = re.match(r"(?:stop|cancel)(?: agent)?\s+([\w-]+)$", phrase)
    if stop:
        return VoiceCommand("stop", stop.group(1))
    role = "general"
    role_match = re.match(r"(?:spawn|start|run|create)(?: a| an)? (coder|planner|general)(?: agent)?(?: to)?\s+(.+)", phrase)
    if role_match:
        return VoiceCommand("spawn", role_match.group(2).strip(), role_match.group(1))
    task_match = re.match(r"(?:spawn|start|run|create)(?: an? agent)?(?: to)?\s+(.+)", phrase)
    if task_match:
        return VoiceCommand("spawn", task_match.group(1).strip(), role)
    return VoiceCommand("spawn", phrase, role)


class VoiceController:
    """Background microphone listener. Imports optional packages only when started."""

    def __init__(
        self,
        on_command: Callable[[VoiceCommand], None],
        on_state: Callable[[str], None],
        wake_word: str = "clicky",
    ) -> None:
        self.on_command = on_command
        self.on_state = on_state
        self.wake_word = wake_word
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._speaker = None
        self._listener_process: subprocess.Popen[str] | None = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._listen, daemon=True, name="clicky-voice")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._listener_process is not None:
            self._listener_process.terminate()
            self._listener_process = None
        self.on_state("Voice off")

    def speak(self, text: str) -> None:
        def run() -> None:
            try:
                import pyttsx3

                if self._speaker is None:
                    self._speaker = pyttsx3.init()
                self._speaker.say(text)
                self._speaker.runAndWait()
            except Exception:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _listen(self) -> None:
        try:
            import speech_recognition as sr
        except ImportError:
            self._listen_with_windows()
            return
        recognizer = sr.Recognizer()
        try:
            microphone = sr.Microphone()
        except (OSError, AttributeError) as exc:
            self.on_state(f"Microphone unavailable: {exc}")
            return
        self.on_state(f'Listening for “{self.wake_word}”')
        awaiting = False
        with microphone as source:
            try:
                recognizer.adjust_for_ambient_noise(source, duration=0.5)
            except Exception:
                pass
            while not self._stop.is_set():
                try:
                    audio = recognizer.listen(source, timeout=1, phrase_time_limit=8)
                    text = recognizer.recognize_google(audio)
                    command = parse_command(
                        f"{self.wake_word} {text}" if awaiting else text,
                        self.wake_word,
                    )
                    if command is None:
                        continue
                    if command.action == "await_command":
                        awaiting = True
                        self.on_state("Wake word heard — say a command")
                        self.speak("Yes?")
                        continue
                    awaiting = False
                    self.on_state(f'Heard: “{text}”')
                    self.on_command(command)
                    if command.action == "voice_off":
                        self._stop.set()
                except sr.WaitTimeoutError:
                    continue
                except sr.UnknownValueError:
                    self.on_state("Listening — speech not understood")
                except sr.RequestError as exc:
                    self.on_state(f"Speech service unavailable: {exc}")
                    return
                except Exception as exc:
                    self.on_state(f"Voice error: {exc}")
                    return

    def _listen_with_windows(self) -> None:
        """Use Windows' built-in System.Speech when Python speech packages are absent."""
        script = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$engine.SetInputToDefaultAudioDevice()
$engine.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$wakeChoices = New-Object System.Speech.Recognition.Choices
$wakeChoices.Add("clicky")
$wakeChoices.Add("hey clicky")
$wakeBuilder = New-Object System.Speech.Recognition.GrammarBuilder
$wakeBuilder.Append($wakeChoices)
$wakeGrammar = New-Object System.Speech.Recognition.Grammar($wakeBuilder)
$wakeGrammar.Name = "Clicky wake word"
$wakeGrammar.Priority = 127
$engine.LoadGrammar($wakeGrammar)
while ($true) {
    $result = $engine.Recognize([TimeSpan]::FromSeconds(1))
    if ($null -ne $result -and $result.Text) {
        [Console]::Out.WriteLine($result.Text)
        [Console]::Out.Flush()
    }
}
"""
        try:
            self._listener_process = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, FileNotFoundError) as exc:
            self.on_state(f"Voice unavailable: {exc}")
            return
        self.on_state(f'Listening for "{self.wake_word}" (Windows speech)')
        assert self._listener_process.stdout is not None
        awaiting_command = False
        while not self._stop.is_set():
            text = self._listener_process.stdout.readline()
            if not text:
                break
            spoken = text.strip()
            command = parse_command(
                f"{self.wake_word} {spoken}" if awaiting_command else spoken,
                self.wake_word,
            )
            if command is None:
                self.on_state(f'Heard "{spoken}" - waiting for "Clicky"')
                continue
            if command.action == "await_command":
                awaiting_command = True
                self.on_state("Heard Clicky - listening for your command")
                self.speak("Yes?")
                continue
            awaiting_command = False
            self.on_state(f'Heard command: "{spoken}"')
            self.on_command(command)
            if command.action == "voice_off":
                self._stop.set()
        process = self._listener_process
        self._listener_process = None
        if process and process.poll() is None:
            process.terminate()
        if not self._stop.is_set() and process:
            error = process.stderr.read().strip() if process.stderr else ""
            self.on_state(f"Windows voice unavailable: {error or 'recognizer stopped'}")
