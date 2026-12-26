"""Ask GitHub which version is on the main branch. Only when the button is pressed; nothing is
downloaded or installed. The token never leaves this module except in the request to GitHub."""
import re, urllib.error, urllib.request

REPO = re.compile(r"[\w.-]+/[\w.-]+")
VERSION = re.compile(r"\d+(\.\d+){0,3}")
NOT_FOUND = "Not found. Check MUSTER_GITHUB_REPO and that the token can read it."
UNREADABLE = "GitHub sent an answer Muster could not read."
REFUSED = {401: "GitHub refused the token. It may have expired.",
           403: "GitHub refused the request. Check the token's access, or try again later.",
           429: "GitHub refused the request. Check the token's access, or try again later.",
           404: NOT_FOUND}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect could carry the token somewhere else


def fetch(repo, token, base="https://api.github.com"):
    """(status, first 100 bytes of the body). Raises OSError if GitHub cannot be reached."""
    request = urllib.request.Request(
        "%s/repos/%s/contents/VERSION?ref=main" % (base, repo),
        headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github.raw+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "Muster"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=10) as r:
            return r.status, r.read(100)
    except urllib.error.HTTPError as e:
        e.close()
        return e.code, b""


def _result(state, message, latest=None):
    return {"state": state, "latest": latest, "message": message}


def check(current, repo, token, fetch=fetch):
    if not repo or not token:
        return _result("not_set_up", "Update checking is not set up.")
    if not REPO.fullmatch(repo):
        return _result("failed", NOT_FOUND)
    try:
        status, body = fetch(repo, token)
    except Exception:  # its text could include the token, so it is not shown
        return _result("failed", "Could not reach GitHub.")
    if status in REFUSED:
        return _result("failed", REFUSED[status])
    try:
        latest = body.decode("ascii").strip() if status == 200 else ""
    except UnicodeDecodeError:
        latest = ""
    if not VERSION.fullmatch(latest) or not VERSION.fullmatch(current or ""):
        return _result("failed", UNREADABLE)
    if tuple(map(int, latest.split("."))) > tuple(map(int, current.split("."))):
        return _result("available", "Version %s is available. Update the NAS by hand: see the README." % latest,
                       latest)
    return _result("current", "Up to date (version %s)." % current, latest)
