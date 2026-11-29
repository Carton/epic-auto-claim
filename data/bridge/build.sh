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

# The autoconfig files make Firefox install the extension as a temporary add-on at every
# startup (a release build refuses permanently installed unsigned add-ons). Without them the
# browser starts but the bridge never connects.
mkdir -p "$firefox/defaults/pref"
cat > "$firefox/defaults/pref/autoconfig.js" <<'EOF'
// Local startup configuration: see epic-bridge.cfg in the install directory.
pref("general.config.filename", "epic-bridge.cfg");
pref("general.config.obscure_value", 0);
pref("general.config.sandbox_enabled", false);
pref("browser.dom.window.dump.enabled", true);
EOF
cat > "$firefox/epic-bridge.cfg" <<EOF
// Epic Bridge autoconfig. Firefox evaluates this file once per startup with system
// privileges. After the UI is up it loads the local bridge add-on as a temporary add-on,
// which is the only way to run unsigned local code in a release build.
(() => {
  const ADDON_DIR = "$bridge/ext";
  const report = msg => dump("EPIC-BRIDGE " + msg + "\n");
  const install = () => {
    try {
      const { AddonManager } = ChromeUtils.importESModule("resource://gre/modules/AddonManager.sys.mjs");
      const dir = Cc["@mozilla.org/file/local;1"].createInstance(Components.interfaces.nsIFile);
      dir.initWithPath(ADDON_DIR);
      AddonManager.installTemporaryAddon(dir).then(
        addon => report("add-on installed: " + addon.id + " " + addon.version),
        error => report("add-on install failed: " + error),
      );
    } catch (error) {
      report("add-on install error: " + error);
    }
  };
  Services.obs.addObserver({
    observe() {
      try {
        const timer = Cc["@mozilla.org/timer;1"].createInstance(Components.interfaces.nsITimer);
        timer.initWithCallback({ notify: install }, 1000, Components.interfaces.nsITimer.TYPE_ONE_SHOT);
      } catch (error) {
        report("timer error: " + error);
      }
    },
  }, "final-ui-startup");
})();
EOF
echo "built $bridge/epic-bridge.xpi and the autoconfig in $firefox"
