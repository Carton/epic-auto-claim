#!/bin/bash
# Register the native messaging host and install the Firefox autoconfig that loads the bridge
# extension at every startup (a release build refuses permanently installed unsigned add-ons,
# so it is installed as a temporary one each start instead). The Firefox install is resolved
# the same way data/bridge/br.py resolves it: EPIC_FIREFOX wins, then the bundled runtime,
# then a system-wide firefox.
set -eu
bridge=$(cd "$(dirname "$0")" && pwd)
if [[ -n ${EPIC_FIREFOX:-} ]]; then
  firefox_dir=$(cd "$(dirname "$EPIC_FIREFOX")" && pwd)
elif [[ -x "$bridge/../runtime/firefox-release/current/firefox" ]]; then
  firefox_dir="$bridge/../runtime/firefox-release/current"
else
  printf 'No Firefox found: provision data/runtime/firefox-release or point EPIC_FIREFOX at\n' >&2
  printf 'your firefox binary (e.g. EPIC_FIREFOX=/usr/lib/firefox/firefox ./data/bridge/build.sh).\n' >&2
  exit 1
fi
umask 077
mkdir -p "$HOME/.mozilla/native-messaging-hosts"
cat > "$HOME/.mozilla/native-messaging-hosts/epic_bridge.json" <<JSON
{"name": "epic_bridge", "description": "Epic Bridge local control", "path": "$bridge/host.py", "type": "stdio",
 "allowed_extensions": ["epic-bridge@local"]}
JSON
chmod 600 "$HOME/.mozilla/native-messaging-hosts/epic_bridge.json"

if [[ ! -w "$firefox_dir" ]]; then
  printf 'Cannot write %s - run build.sh with sudo, or point EPIC_FIREFOX at a user-writable Firefox install.\n' "$firefox_dir" >&2
  exit 1
fi
mkdir -p "$firefox_dir/defaults/pref"
cat > "$firefox_dir/defaults/pref/autoconfig.js" <<'EOF'
// Local startup configuration: see epic-bridge.cfg in the install directory.
pref("general.config.filename", "epic-bridge.cfg");
pref("general.config.obscure_value", 0);
pref("general.config.sandbox_enabled", false);
pref("browser.dom.window.dump.enabled", true);
EOF
cat > "$firefox_dir/epic-bridge.cfg" <<EOF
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

# The extracted-.deb runtime layout needs a tiny LD_PRELOAD shim so Xvfb finds its XKB data
# (a system-wide Xvfb does not). The bundled runtime ships the compiled .so; the source is
# kept next to this script so it can be rebuilt.
if [[ -d "$bridge/../runtime/linux" && ! -f "$bridge/../runtime/xvfb-xkb-path.so" ]] && command -v gcc >/dev/null 2>&1; then
  gcc -shared -fPIC -o "$bridge/../runtime/xvfb-xkb-path.so" "$bridge/xvfb-xkb-path.c" \
    && echo "built $bridge/../runtime/xvfb-xkb-path.so"
fi
echo "built the autoconfig in $firefox_dir and registered the native messaging host"
