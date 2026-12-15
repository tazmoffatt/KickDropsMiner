#!/bin/sh
# Start the dashboard and the miner in one container.
set -u

python3 -u /opt/kickdropsminer/ui/ui.py &
UI_PID=$!

python3 -u /opt/kickdropsminer/runner.py &
RUNNER_PID=$!

SHUTTING_DOWN=0
shutdown() {
  if [ "$SHUTTING_DOWN" = "1" ]; then
    return
  fi
  SHUTTING_DOWN=1
  kill -TERM "$RUNNER_PID" "$UI_PID" 2>/dev/null || true
}
trap shutdown TERM INT

wait "$RUNNER_PID"
STATUS=$?

kill -TERM "$UI_PID" 2>/dev/null || true
wait "$UI_PID" 2>/dev/null || true
exit "$STATUS"
