import requests


class SendError(Exception):
    """In words the owner can act on. again: worth another try later (no internet, the service is busy)."""
    def __init__(self, text, again=False):
        super().__init__(text)
        self.again = again


def ask(method, url, who, **kw):
    """An HTTP call → the response (whatever its status). Raises SendError when nobody answers."""
    try:
        return requests.request(method, url, timeout=kw.pop("timeout", 20), allow_redirects=False, **kw)
    except requests.exceptions.SSLError:
        raise SendError(f"The secure connection to {who} failed.") from None
    except requests.Timeout:
        raise SendError(f"{who} did not answer in time.", again=True) from None
    except requests.RequestException as e:
        t = str(e).lower()
        if "name or service" in t or "resolve" in t or "nodename" in t:
            raise SendError(f"{who} was not found: is the box online?", again=True) from None
        raise SendError(f"{who} cannot be reached from the box.", again=True) from None


def data(r):
    try:
        d = r.json()
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def busy(r):
    return r.status_code == 429 or r.status_code >= 500
