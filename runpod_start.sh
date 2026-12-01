#!/usr/bin/env bash
# Container startup for generation or LoRA training, with a shared file browser.
set -Eeuo pipefail
umask 077
KIT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p /workspace
flock -n /tmp/moss-jupyter-8888.lock python3 -u "$KIT/pod_jupyter.py" </dev/null &
if [[ "${1:-}" == "train" ]]; then
    shift
    exec python3 -u "$KIT/training/inbox.py" "$@"
fi
# Keep PID 1 separate so --stop can stop generation while leaving the Pod available
# for a later LoRA training job. Never restart an intentionally stopped server.
bash "$KIT/start.sh" &
generation_pid=$!
trap 'kill -TERM "$generation_pid" 2>/dev/null || true; exit 0' TERM INT
wait "$generation_pid" || true
echo 'Generation process ended. Pod remains available for training or restart.'
sleep infinity &
wait $!
