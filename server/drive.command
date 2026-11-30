#!/bin/bash
# Start Nimbus with Google Drive connected. Same as: nimbus
exec "$(dirname "$0")/nimbus.sh" --pause-on-exit "$@"
