"""A log file that cannot fill the disk. A Windows scheduled task has no console."""
import os, threading


class LogFile:
    def __init__(self, path, limit=1_000_000):
        self.path, self.limit, self.lock = str(path), limit, threading.Lock()
        self._open()

    def _open(self):
        self.file = open(self.path, "a", encoding="utf-8", errors="replace", newline="")
        self.size = os.path.getsize(self.path)

    def write(self, text):
        with self.lock:
            kept = text[-self.limit:]
            if self.size and self.size + len(kept) > self.limit:
                self.file.close()
                try:
                    os.replace(self.path, self.path + ".old")
                except OSError:  # something is reading it: start over instead
                    os.truncate(self.path, 0)
                self._open()
            self.file.write(kept)
            self.file.flush()
            self.size += len(kept)
        return len(text)

    def flush(self):
        pass  # every write is already flushed

    def close(self):
        self.file.close()
