#!/bin/bash
# Double-click to start Nimbus — everything in one go (Google Drive too, if you've set up rclone).
# Close this window to stop it. Same as typing `nimbus` in Terminal.
exec "$(dirname "$0")/nimbus.sh" --pause-on-exit "$@"
