#!/bin/bash
# Stop Job Watcher and remove it from login. Jobs, settings and the saved password are kept.
set -euo pipefail
launchctl bootout "gui/$UID/com.jobwatcher" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/com.jobwatcher.plist"
echo "Job Watcher has stopped. Your jobs and settings are still in this folder."
