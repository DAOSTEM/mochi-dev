"""Share your Mochi with a temporary public link (for class, family, a demo).

    python3 share_mochi.py              first child in the database
    python3 share_mochi.py Amy          Amy's Mochi
    python3 share_mochi.py Amy --minutes 30

What happens: Mochi's web page starts on this Pi (only this Pi can reach it), then
cloudflared opens a temporary tunnel and prints a https://xxxx.trycloudflare.com link.
Visitors need the PIN shown below. Ctrl+C (or the time limit) closes the link at once.
No account is needed. The link changes every time. Do not leave it running for days.
"""
import argparse, re, shutil, subprocess, sys, threading, time
from collections import deque

from ai_pet import web

URL = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
INSTALL = ("cloudflared is not installed. Install it once:\n"
           "  curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-arm64.deb -o cloudflared.deb\n"
           "  sudo dpkg -i cloudflared.deb && rm cloudflared.deb")


def main():
    ap = argparse.ArgumentParser(description="Share Mochi with a temporary public link")
    ap.add_argument("name", nargs="?", help="child's name (default: first child)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--minutes", type=int, default=60, help="the link closes by itself after this many minutes")
    a = ap.parse_args()

    exe = shutil.which("cloudflared")
    if not exe:
        print(INSTALL)
        return 1
    try:
        httpd = web.create_server(a.name, a.port)
    except OSError as e:
        print("Could not start the web page on port " + str(a.port) + ": " + str(e))
        print("Is another Mochi still running? Try:  python3 share_mochi.py --port 8001")
        return 1
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    proc = subprocess.Popen([exe, "tunnel", "--url", "http://127.0.0.1:" + str(a.port)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    seen = {"url": None}
    tail = deque(maxlen=10)

    def read_output():
        for line in proc.stdout:          # keep reading, or the pipe fills up and cloudflared stops
            tail.append(line.rstrip())
            m = URL.search(line)
            if m and not seen["url"]:
                seen["url"] = m.group(0)
    threading.Thread(target=read_output, daemon=True).start()

    print("Opening the tunnel...")
    start = time.time()
    try:
        while not seen["url"]:
            if proc.poll() is not None or time.time() - start > 60:
                print("\nCould not get a public link. Last messages from cloudflared:")
                print("\n".join(tail))
                return 1
            time.sleep(0.3)
        deadline = time.time() + a.minutes * 60
        print("\n" + "=" * 62)
        print("  " + httpd.child_name + "'s Mochi is online!")
        print("")
        print("  LINK:  " + seen["url"])
        print("  PIN:   " + httpd.pin)
        print("")
        print("  It can take 10-30 seconds before the link opens.")
        print("  The link closes in " + str(a.minutes) + " minutes, or press Ctrl+C.")
        print("  Only give the link and PIN to people you trust.")
        print("=" * 62 + "\n")
        while time.time() < deadline:
            if proc.poll() is not None:
                print("The tunnel stopped. Last messages from cloudflared:")
                print("\n".join(tail))
                return 1
            time.sleep(1)
        print("Time is up. Closing the link.")
        return 0
    except KeyboardInterrupt:
        print("\nClosing the link.")
        return 0
    finally:
        proc.terminate()
        httpd.shutdown()


if __name__ == "__main__":
    sys.exit(main())
