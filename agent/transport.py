"""One JSON POST to the hub."""
import http.client, json, urllib.error, urllib.request


def post(url, body, token=None, timeout=10):
    """(status, reply). Raises OSError if the hub cannot be reached."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, json.dumps(body).encode(), headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        try:
            with opener.open(request, timeout=timeout) as response:
                status, raw = response.status, response.read(100000)
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read(100000)
    except http.client.HTTPException as e:
        raise OSError(type(e).__name__)
    try:
        reply = json.loads(raw)
    except ValueError:
        reply = None
    return status, reply if isinstance(reply, dict) else {}
