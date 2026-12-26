"""Which kind of computer the Add a device box suggests for a browser. Runs where node is installed."""
import json, shutil, subprocess, unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "web" / "platform.js"
NODE = shutil.which("node")
SAFARI = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"
WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"
CASES = [
    ("mac", SAFARI, 0),
    (None, SAFARI, 5),  # an iPad that identifies itself as a Mac
    ("windows", WINDOWS, 0),
    ("windows", WINDOWS, 10),
    (None, "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148", 5),
    (None, "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 Chrome/140.0 Mobile Safari/537.36", 5),
    (None, "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 Chrome/140.0 Safari/537.36", 0),
    ("linux", "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0", 0),
    (None, "Mozilla/5.0 (Windows NT 10.0; Win64; x64; Xbox; Xbox One) AppleWebKit/537.36 Edge/44", 0),
    (None, "", 0),
]


@unittest.skipUnless(NODE, "needs node")
class SuggestTest(unittest.TestCase):
    def test_suggestions(self):
        code = ("const suggest=require(%s);console.log(JSON.stringify(%s.map(c=>suggest(c[1],c[2]))))"
                % (json.dumps(str(SCRIPT)), json.dumps(CASES)))
        done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [case[0] for case in CASES])


if __name__ == "__main__":
    unittest.main()
