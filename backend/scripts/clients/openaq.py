"""Rate-limited OpenAQ v3 client with explicit upstream errors."""

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request


class Client:
    def __init__(self, key):
        self.key, self.next_request = key, 0

    def get(self, path, parameters=None):
        for attempt in range(2):
            time.sleep(max(0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + 2.0
            url = "https://api.openaq.org/v3/" + path
            if parameters:
                url += "?" + urllib.parse.urlencode(parameters)
            request = urllib.request.Request(url, headers={"X-API-Key": self.key})
            try:
                with urllib.request.urlopen(request, timeout=25) as response:
                    raw = response.read()
                    result = json.loads(raw)
                    if not isinstance(result.get("results"), list):
                        raise ValueError("Missing results array")
                    return result, hashlib.sha256(raw).hexdigest()
            except urllib.error.HTTPError as error:
                if error.code == 429:
                    delay = error.headers.get("Retry-After", "60")
                    raise RuntimeError(f"rate_limited_retry_after_{delay}") from None
                if error.code < 500 or attempt == 1:
                    raise RuntimeError(f"http_{error.code}") from None
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                if attempt == 1:
                    raise RuntimeError(type(error).__name__) from None
            self.next_request = max(self.next_request, time.monotonic() + 3)
        raise RuntimeError("request_failed")
