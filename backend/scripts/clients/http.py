"""Fetch public JSON without hiding HTTP or transport failures."""

import json
import socket
import urllib.error
import urllib.parse
import urllib.request


def request_json(url, params, headers=None):
    request = urllib.request.Request(
        url + "?" + urllib.parse.urlencode(params), headers=headers or {}
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            body = response.read()
            return json.loads(body), body, None
    except urllib.error.HTTPError as error:
        return None, None, {"status": "http_error", "http_status": error.code}
    except (
        urllib.error.URLError,
        TimeoutError,
        socket.timeout,
        json.JSONDecodeError,
    ) as error:
        return (
            None,
            None,
            {"status": "request_failed", "error_type": type(error).__name__},
        )
