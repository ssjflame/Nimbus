#!/bin/bash
# Start Nimbus and put it online with Tailscale Funnel (no Google Drive). Same as: nimbus --host --no-drive
exec "$(dirname "$0")/nimbus.sh" --host --no-drive --pause-on-exit "$@"
