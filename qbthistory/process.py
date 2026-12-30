"""Starting and stopping the hidden copy."""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ENTRY = Path(__file__).resolve().parent.parent / "qbt_history.py"


def windowless_python():
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return pythonw if pythonw.exists() else exe


def stop_running(run_file):
    """Ask the running copy to save and exit. Never touches any other process."""
    try:
        run = json.loads(run_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("No running copy found.")
        return
    req = urllib.request.Request(f"http://127.0.0.1:{run['port']}/api/stop", b"",
                                 {"X-Token": run["token"]})
    try:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5).read()
    except urllib.error.HTTPError:
        sys.exit(f"Port {run['port']} is in use by something other than this script's "
                 "last run, so nothing was stopped.")
    except OSError:
        run_file.unlink(missing_ok=True)  # left over from a crash or a shutdown
        print("It wasn't running.")
        return
    for _ in range(150):
        if not run_file.exists():
            print("Stopped, and everything is saved.")
            return
        time.sleep(.1)
    sys.exit("It was asked to stop but hasn't finished after 15 seconds.")


def start_hidden(args, run_file):
    cmd = [str(windowless_python()), str(ENTRY), "--url", args.url,
           "--port", str(args.port), "--db", str(args.db.resolve())]
    detach = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
              if os.name == "nt" else {"start_new_session": True})
    child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, cwd=str(ENTRY.parent), **detach)
    for _ in range(300):
        if run_file.exists():
            print(f"Running hidden. Charts: http://127.0.0.1:{args.port}")
            return
        if child.poll() is not None:
            sys.exit(f"It didn't start. See {args.db.with_suffix('.log')}")
        time.sleep(.1)
    sys.exit("It's still starting after 30 seconds. Try the page in a minute, or see "
             f"{args.db.with_suffix('.log')}")
