#!/bin/sh
set -eu
: "${SCOUT_SSH_HOST:?Specify the SSH host alias for Villa Scout}"
exec /usr/bin/ssh -NT -a -o BatchMode=yes -o ExitOnForwardFailure=yes \
    -o StrictHostKeyChecking=yes -o ServerAliveInterval=20 -o ServerAliveCountMax=3 \
    -R 127.0.0.1:18767:127.0.0.1:8767 -- "$SCOUT_SSH_HOST"
