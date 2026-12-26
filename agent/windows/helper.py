"""Runs helper.ps1, which asks Windows for the readings that have no quick direct call.
One helper stays running and prints a line of JSON every 5 s, so that PowerShell is not
started over and over."""
import json, os, subprocess, threading, time
from pathlib import Path

from agent.windows import NO_WINDOW, POWERSHELL, environment

SCRIPT = Path(__file__).with_name("helper.ps1")
FIRST_LINE = 60  # the first query after a restart of the PC can be slow
RESTART = 30     # never start it more often than this
# A working folder inside the agent's folder would stop an update or uninstall from removing it.
NEUTRAL = os.environ.get("SystemRoot") or os.path.abspath(os.sep)


class Helper:
    def __init__(self, command=None, max_age=15, clock=time.monotonic):
        """command is the helper without its arguments; given, it replaces helper.ps1 in tests."""
        self.command, self.max_age, self.clock = command, max_age, clock
        self.process, self.started, self.line = None, None, None  # line: (readings, when received)

    def _base(self):
        return self.command or [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                "-File", str(SCRIPT)]

    def latest(self):
        """The newest readings, or None. A helper that has ended or gone quiet is replaced."""
        now = self.clock()
        line = self.line
        fresh = line is not None and now - line[1] <= self.max_age
        if self.process is None:
            self._start()
        elif now - self.started >= RESTART:
            quiet = not fresh and (line is not None or now - self.started >= FIRST_LINE)
            if quiet or self.process.poll() is not None:
                self.close()
                self._start()
                return None
        return line[0] if fresh else None

    def _start(self):
        self.started, self.line = self.clock(), None
        command = self._base() if self.command else self._base() + ["-ParentId", str(os.getpid())]
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, cwd=NEUTRAL,
                                            env=environment())
        except OSError as e:
            self.process = None
            print("could not start the helper:", e, flush=True)
            return
        threading.Thread(target=self._read, args=(self.process,), daemon=True).start()

    def _read(self, process):
        with process.stdout:
            for raw in process.stdout:
                try:
                    readings = json.loads(raw.decode("utf-8", "replace").lstrip("﻿"))
                except ValueError:
                    continue  # a cut-off or stray line
                if isinstance(readings, dict) and process is self.process:
                    self.line = (readings, self.clock())

    def once(self, section):
        """One set of readings from a helper run for just that."""
        done = subprocess.run(self._base() + ["-Once", section], capture_output=True, timeout=60,
                              check=True, creationflags=NO_WINDOW, cwd=NEUTRAL,
                              env=environment())
        return json.loads(done.stdout.decode("utf-8", "replace").lstrip("﻿"))

    def close(self):
        process, self.process = self.process, None
        if process and process.poll() is None:
            process.kill()
            process.wait(timeout=10)
