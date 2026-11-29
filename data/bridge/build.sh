#!/bin/sh
# Package the extension and register its native messaging host. Firefox loads the add-on
# itself through epic-bridge.cfg in the install directory, so nothing is copied there.
set -eu
bridge=$(cd "$(dirname "$0")" && pwd)
firefox="$bridge/../runtime/firefox-release/current"
python3 -I - "$bridge" <<'PY'
import os, sys, zipfile
bridge = sys.argv[1]
src = os.path.join(bridge, "ext")
with zipfile.ZipFile(os.path.join(bridge, "epic-bridge.xpi"), "w", zipfile.ZIP_DEFLATED) as z:
    for name in sorted(os.listdir(src)):
        z.write(os.path.join(src, name), name)
PY
umask 077
mkdir -p "$HOME/.mozilla/native-messaging-hosts"
cat > "$HOME/.mozilla/native-messaging-hosts/epic_bridge.json" <<JSON
{"name": "epic_bridge", "description": "Epic Bridge local control", "path": "$bridge/host.py", "type": "stdio",
 "allowed_extensions": ["epic-bridge@local"]}
JSON
chmod 600 "$HOME/.mozilla/native-messaging-hosts/epic_bridge.json"
echo "built $bridge/epic-bridge.xpi"
