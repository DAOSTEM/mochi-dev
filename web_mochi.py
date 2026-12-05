"""Web Mochi on this Pi only (no public link).

    python3 web_mochi.py            first child in the database
    python3 web_mochi.py Amy        Amy's Mochi
    python3 web_mochi.py Amy 9000   use another port

Open http://127.0.0.1:8000 on the Pi, or use share_mochi.py to get a temporary public link.
"""
import sys
from ai_pet import web

if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else None
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
    web.run(name, port)
