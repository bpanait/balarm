#!/usr/bin/env bash
# Creates the E2E AVD and boots it headless, then waits for sys.boot_completed.
#
# Every wait is bounded and the emulator process is watched, so a crash or a hang fails the
# step within minutes with the emulator log printed, instead of blocking until the job timeout.
# The emulator's audio goes to PulseAudio when a server is running (the host-side recording is
# an optional second capture point). If the emulator does not come up with PulseAudio it is
# restarted once with the null audio driver: guest audio still flows to the gRPC audio stream,
# which is what the tests assert on.
#
# Environment: ANDROID_HOME, AVD, SYSTEM_IMAGE, ARTIFACTS (required);
#   BOOT_TIMEOUT (s, default 600), ADB_TIMEOUT (s, default 240), GRPC_PORT (default 8554),
#   EMULATOR_AUDIO (pa|none, default pa if `pactl info` works, else none),
#   DATA_PARTITION (default 6G: the profile's 10G does not fit on a hosted runner, and the emulator
#     raises anything below 6G back to 6G for this image),
#   SCREEN_WIDTH/SCREEN_HEIGHT/SCREEN_DENSITY (default 720/1280/320),
#   EMULATOR_EXTRA_ARGS (appended to the emulator command line),
#   REQUIRE_ACCEL (default 1; 0 only for local debugging with software emulation).
set -euo pipefail

: "${ANDROID_HOME:?}" "${AVD:?}" "${SYSTEM_IMAGE:?}" "${ARTIFACTS:?}"
BOOT_TIMEOUT="${BOOT_TIMEOUT:-600}"
ADB_TIMEOUT="${ADB_TIMEOUT:-240}"
GRPC_PORT="${GRPC_PORT:-8554}"
SERIAL=emulator-5554
EMULATOR="$ANDROID_HOME/emulator/emulator"
AVDMANAGER="$ANDROID_HOME/cmdline-tools/balarm/bin/avdmanager"
ADB="$ANDROID_HOME/platform-tools/adb"
AVD_DIR="${ANDROID_AVD_HOME:-${ANDROID_USER_HOME:-$HOME/.android}/avd}/$AVD.avd"
mkdir -p "$ARTIFACTS"

if [ -z "${EMULATOR_AUDIO:-}" ]; then
  if pactl info > /dev/null 2>&1; then EMULATOR_AUDIO=pa; else EMULATOR_AUDIO=none; fi
fi

"$EMULATOR" -version | head -n 1
if ! "$EMULATOR" -accel-check; then
  if [ "${REQUIRE_ACCEL:-1}" = 1 ]; then echo "::error::hardware acceleration is not available"; exit 1; fi
  echo "warning: no hardware acceleration; continuing because REQUIRE_ACCEL=0"
fi

echo no | "$AVDMANAGER" create avd -n "$AVD" -k "$SYSTEM_IMAGE" -d pixel_7 --force > /dev/null

set_avd_option() {  # key value
  local config="$AVD_DIR/config.ini"
  if grep -q "^$1=" "$config"; then sed -i "s|^$1=.*|$1=$2|" "$config"; else echo "$1=$2" >> "$config"; fi
}
# The emulator refuses to start unless the data partition plus 2 GB headroom fits on the disk.
set_avd_option disk.dataPartition.size "${DATA_PARTITION:-6G}"
cores=$(nproc); [ "$cores" -gt 4 ] && cores=4
set_avd_option hw.cpu.ncores "$cores"
# The screen is drawn in software (swiftshader). On a 2-core runner a 1080x2400 screen starved
# the emulator's audio thread (about a quarter of the alarm audio lost while the shade
# animated); 720x1280 needs about a third of the rendering work.
set_avd_option hw.lcd.width "${SCREEN_WIDTH:-720}"
set_avd_option hw.lcd.height "${SCREEN_HEIGHT:-1280}"
set_avd_option hw.lcd.density "${SCREEN_DENSITY:-320}"
grep -E "^(disk.dataPartition.size|hw.cpu.ncores|hw.lcd.(width|height|density))=" "$AVD_DIR/config.ini"
echo "AVD directory: $AVD_DIR"
df -h "$AVD_DIR" | tail -n 1

"$ADB" start-server > /dev/null

emulator_pid=""

start_emulator() {  # $1 = audio driver
  local log="$ARTIFACTS/emulator-$1.log"
  echo "Starting emulator (audio driver: $1, log: $log)"
  # shellcheck disable=SC2086 # EMULATOR_EXTRA_ARGS is a word list on purpose.
  QEMU_AUDIO_DRV="$1" nohup "$EMULATOR" -avd "$AVD" -no-window -no-snapshot -no-boot-anim -no-metrics \
    -gpu swiftshader_indirect -camera-back none -camera-front none -grpc "$GRPC_PORT" \
    ${EMULATOR_EXTRA_ARGS:-} > "$log" 2>&1 < /dev/null &
  emulator_pid=$!
}

stop_emulator() {
  timeout 20 "$ADB" -s "$SERIAL" emu kill > /dev/null 2>&1 || true
  for _ in $(seq 1 20); do kill -0 "$emulator_pid" 2> /dev/null || break; sleep 1; done
  kill -9 "$emulator_pid" 2> /dev/null || true
  pkill -9 -f "qemu-system-x86_64.*-avd $AVD" 2> /dev/null || true
  rm -f "$AVD_DIR/"*.lock
  rm -rf "$AVD_DIR/"*.lock.d 2> /dev/null || true
}

show_log() {  # $1 = audio driver
  grep -m 3 -E "FATAL|ERROR" "$ARTIFACTS/emulator-$1.log" | sed 's/^/::error::/' || true
  echo "::group::emulator-$1.log (last 120 lines)"
  tail -n 120 "$ARTIFACTS/emulator-$1.log" || true
  echo "::endgroup::"
}

# Returns 0 when booted, 1 if the emulator exited, 2 if adb never saw it, 3 on boot timeout.
wait_for_boot() {
  local start=$SECONDS state booted next_report=0 elapsed
  while :; do
    elapsed=$((SECONDS - start))
    if ! kill -0 "$emulator_pid" 2> /dev/null; then
      echo "::warning::emulator exited after ${elapsed}s"
      return 1
    fi
    state=$(timeout 10 "$ADB" -s "$SERIAL" get-state 2> /dev/null | tr -d '\r' || true)
    booted=""
    if [ "$state" = device ]; then
      booted=$(timeout 10 "$ADB" -s "$SERIAL" shell getprop sys.boot_completed 2> /dev/null | tr -d '\r' || true)
      [ "$booted" = 1 ] && { echo "Booted after ${elapsed}s"; return 0; }
    fi
    if [ "$elapsed" -ge "$next_report" ]; then
      echo "  ${elapsed}s: adb state='${state:-none}' boot_completed='${booted}'"
      next_report=$((elapsed + 30))
    fi
    if [ -z "$state" ] && [ "$elapsed" -ge "$ADB_TIMEOUT" ]; then
      echo "::warning::adb did not see $SERIAL within ${ADB_TIMEOUT}s"
      return 2
    fi
    if [ "$elapsed" -ge "$BOOT_TIMEOUT" ]; then
      echo "::warning::not booted within ${BOOT_TIMEOUT}s"
      return 3
    fi
    sleep 5
  done
}

drivers=("$EMULATOR_AUDIO")
[ "$EMULATOR_AUDIO" != none ] && drivers+=(none)

for driver in "${drivers[@]}"; do
  start_emulator "$driver"
  status=0
  wait_for_boot || status=$?
  if [ "$status" -eq 0 ]; then
    echo "$driver" > "$ARTIFACTS/emulator-audio-driver.txt"
    [ -n "${GITHUB_ENV:-}" ] && echo "BALARM_EMULATOR_AUDIO=$driver" >> "$GITHUB_ENV"
    cp "$ARTIFACTS/emulator-$driver.log" "$ARTIFACTS/emulator.log"
    timeout 20 "$ADB" -s "$SERIAL" shell getprop ro.build.fingerprint | tee -a "$ARTIFACTS/sdk-versions.txt"
    exit 0
  fi
  show_log "$driver"
  stop_emulator
done

echo "::error::the emulator did not boot (tried audio drivers: ${drivers[*]})"
exit 1
