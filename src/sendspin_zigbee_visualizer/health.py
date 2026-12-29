"""Check the service independently of companion availability or playback."""

import json
from pathlib import Path
from urllib.request import Request, urlopen


def main():
    token = Path("/data/settings-token").read_text().strip()
    req = Request("http://127.0.0.1:8965/status", headers={"Authorization": f"Bearer {token}"})
    with urlopen(req, timeout=3) as response:
        if "companion_available" not in json.load(response):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
