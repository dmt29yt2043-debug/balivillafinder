#!/bin/bash
set -eu
cd "$(dirname "$0")"
umask 077
nohup /usr/bin/python3 watch_whatsapp.py </dev/null >/dev/null 2>&1 &
if /usr/bin/curl --silent --fail --max-time 2 'http://127.0.0.1:8766/api/state?mode=work' | /usr/bin/python3 -c 'import json,sys; assert json.load(sys.stdin)["mode"]=="work"' 2>/dev/null; then
  open 'http://127.0.0.1:8766/'
  exit
fi
/usr/bin/python3 app.py serve &
pipeline_pid=$!
trap 'kill "$pipeline_pid" 2>/dev/null || true' EXIT
for try in {1..40}; do
  if /usr/bin/curl --silent --fail --max-time 1 'http://127.0.0.1:8766/' >/dev/null; then
    open 'http://127.0.0.1:8766/'
    break
  fi
  sleep 0.25
done
wait "$pipeline_pid"

