#!/bin/bash
# Start Nimbus without Google Drive (Nimbus.command does everything). Same as: nimbus --no-drive
exec "$(dirname "$0")/nimbus.sh" --no-drive --pause-on-exit "$@"
