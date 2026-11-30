#!/bin/bash
# Stops Nimbus, takes it offline and disconnects Google Drive. Same as: nimbus stop
"$(dirname "$0")/nimbus.sh" stop
read -r -p "  Press Enter to close…"
