"""What enrolling needs to know about this PC."""
import re, subprocess

from agent.windows import NO_WINDOW, POWERSHELL, environment

# Values that many PC makers leave in the serial number field.
PLACEHOLDERS = ("0123456789", "123456789", "1234567890", "12345678")


def serial_number(run=subprocess.run):
    """This PC's serial number, or None if it has none or only a placeholder."""
    try:
        out = run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
                   "(Get-CimInstance Win32_BIOS).SerialNumber"],
                  capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW,
                  env=environment()).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    value = (out or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9]{8,32}", value):  # the dashboard's rule
        return None
    if value in PLACEHOLDERS or len(set(value.upper())) == 1:
        return None
    return value
