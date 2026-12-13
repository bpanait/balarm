#!/usr/bin/env bash
# Install the Android SDK packages Balarm needs into $ANDROID_HOME.
# Usage: scripts/install-android-sdk.sh [--emulator]
# Expected versions are checked and reported; a mismatch is a warning, because
# sdkmanager can only install the current revision of a package.
set -euo pipefail

: "${ANDROID_HOME:?set ANDROID_HOME}"
CMDLINE_TOOLS_URL="https://dl.google.com/android/repository/commandlinetools-linux-17093898_latest.zip"
CMDLINE_TOOLS_SHA1="004febf4fc1c08a429c3a8bb9811ce5b48c69652"
SYSTEM_IMAGE="system-images;android-37.0;google_apis;x86_64"
EXPECTED_EMULATOR="37.3.10"
EXPECTED_IMAGE_REV="8"

SDKMANAGER="$ANDROID_HOME/cmdline-tools/balarm/bin/sdkmanager"
if [ ! -x "$SDKMANAGER" ]; then
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/cmdline.zip" "$CMDLINE_TOOLS_URL"
  echo "$CMDLINE_TOOLS_SHA1  $tmp/cmdline.zip" | sha1sum -c -
  mkdir -p "$ANDROID_HOME/cmdline-tools"
  unzip -q "$tmp/cmdline.zip" -d "$tmp"
  rm -rf "$ANDROID_HOME/cmdline-tools/balarm"
  mv "$tmp/cmdline-tools" "$ANDROID_HOME/cmdline-tools/balarm"
  rm -rf "$tmp"
fi

yes | "$SDKMANAGER" --licenses > /dev/null 2>&1 || true
packages=("platform-tools" "platforms;android-37.0" "build-tools;36.0.0")
if [ "${1:-}" = "--emulator" ]; then
  packages+=("emulator" "$SYSTEM_IMAGE")
fi
"$SDKMANAGER" --install "${packages[@]}" | grep -vE '^\[=*' || true

if [ "${1:-}" = "--emulator" ]; then
  emu="$(grep -E '^Pkg.Revision' "$ANDROID_HOME/emulator/source.properties" | cut -d= -f2)"
  img="$(grep -E '^Pkg.Revision' "$ANDROID_HOME/system-images/android-37.0/google_apis/x86_64/source.properties" | cut -d= -f2)"
  echo "emulator $emu, system image revision $img"
  [ "$emu" = "$EXPECTED_EMULATOR" ] || echo "::warning::emulator $emu differs from tested $EXPECTED_EMULATOR"
  [ "$img" = "$EXPECTED_IMAGE_REV" ] || echo "::warning::system image revision $img differs from tested $EXPECTED_IMAGE_REV"
fi
