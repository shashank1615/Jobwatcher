#!/bin/bash
# Run Job Watcher in the background, starting at login.
set -euo pipefail
cd "$(dirname "$0")"
LABEL=com.jobwatcher
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
mkdir -p "$HOME/Library/LaunchAgents" data

/usr/bin/python3 - "$PWD" "$PLIST" "$LABEL" <<'PY'
import plistlib, sys
root, path, label = sys.argv[1:]
with open(path, "wb") as f:
    plistlib.dump({
        "Label": label,
        "ProgramArguments": ["/usr/bin/python3", "-m", "jobwatcher.server"],
        "WorkingDirectory": root,
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "StandardOutPath": root + "/data/log.txt",
        "StandardErrorPath": root + "/data/log.txt",
    }, f)
PY

launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
for _ in 1 2 3 4 5 6 7 8 9 10; do
  launchctl print "gui/$UID/$LABEL" >/dev/null 2>&1 || break
  sleep 0.5
done
launchctl bootstrap "gui/$UID" "$PLIST"
echo "Job Watcher is running. Open http://127.0.0.1:8765"
