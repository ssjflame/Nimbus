#!/bin/bash
# Start Nimbus with Google Drive AND put it online. Same as: nimbus --host
exec "$(dirname "$0")/nimbus.sh" --host --pause-on-exit "$@"
