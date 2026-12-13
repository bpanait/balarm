# Balarm — remote phone alarm

**Status:** Proposed design, not yet implemented or tested  
**Date:** 13 December 2026  
**Scope:** Private Android application for two consenting users, initially Pixel and Samsung Galaxy phones.

## 1. Problem

Both users keep their phones on silent most of the time. Calls and messages are therefore easily missed, even when one person needs the other's immediate attention. The desired interaction is a single button that makes the other phone emit an audible alarm, regardless of whether its ordinary ringtone is muted or the application is open.

Balarm is a supplementary personal attention-request tool, not a safety-critical or emergency-alert system. Push delivery is best-effort, and Google's FCM terms prohibit high-risk uses where failure could cause injury or death. For actual emergencies, use emergency services and other appropriate communication channels rather than relying on Balarm.

## 2. Product requirements

### MVP

- One Android APK, installed on both phones. Each installation can send and receive alarms.
- Explicit, mutual device pairing; only authorized peers can trigger an alarm. Either person can disable reception or revoke access locally at any time.
- One prominent Ring phone button with a short hold or confirmation to prevent accidental activation.
- Audible, recognizable, looping alarm using Android's alarm audio usage, including when the screen is locked or the ordinary ringtone is silent.
- Configurable alarm volume (default: loud, agreed during setup), optional vibration, and a maximum duration. Initial default: 60 seconds.
- An obvious local dismissal action, accessible from a notification and, where allowed, the lock screen. Option to call the sender using the system dialer.
- Clear delivery and playback status for the sender. Never imply that a person heard an alarm merely because a server accepted the request.
- Short-lived requests; an old request must not cause an unexpected alarm hours later.
- No persistent app service, polling or custom socket connection on idle phones.
- A readiness/settings screen, local test alarm and remote test capability.
- Automated testing against real Android emulators, with verification of actual virtual speaker output.
- Direct APK distribution; no requirement to publish to Google Play.

### Non-goals

No messaging, location tracking, contact synchronization, emergency-service integration, iOS, multi-tenant account system, analytics platform or public app store release in the MVP. No guarantee of delivery to an offline, powered-off, force-stopped or otherwise restricted phone. No attempts to defeat OS security or user-imposed permission restrictions.

## 3. Architecture and decisions

```mermaid
sequenceDiagram
    participant S as Sender Android app
    participant B as Balarm API
    participant F as Google FCM
    participant R as Receiver Android app
    S->>B: POST /alarms (authenticated)
    B->>B: Authorize peer; persist request
    B->>F: High-priority data message
    F-->>B: Accepted by FCM
    B-->>S: Request ID / submitted status
    F->>R: Wake and deliver message
    R->>R: Validate, deduplicate, start foreground service
    R->>R: Play local alarm asset
    R-->>B: Received / playback_started events
    S->>B: GET /alarms/{id}
    B-->>S: Latest status
    R->>R: User dismisses; stop and restore settings
    R-->>B: Dismissed event
    S->>B: GET /alarms/{id}
    B-->>S: Dismissed status
```

| Component | Choice | Rationale |
|---|---|---|
| Mobile client | Native Kotlin Android app; Jetpack Compose or a minimal native view | Direct access to audio, foreground services, notifications, Android permissions and lifecycle. One codebase for Pixel and Samsung. |
| Push transport | Firebase Cloud Messaging (FCM) | Existing Google Play Services connection can deliver to dormant apps. No custom idle connection or polling. |
| Backend | Python, FastAPI, one process initially | Familiar, lightweight stack; straightforward authentication, routing, status and test hooks. |
| Persistence | SQLite | A few devices and alarm records do not justify a separate database service. |
| Audio | Bundled WAV file, Android MediaPlayer with USAGE_ALARM | No network fetch, deterministic sound, easy waveform-based testing. |
| Sender status | Short-lived HTTP polling while viewing the request | Simpler than WebSockets; no continual polling on idle phones. |
| Test harness | Python, pytest, ADB, emulator gRPC and NumPy/SciPy | Reproducible power-state tests and independent verification of the sound signal. |
| Distribution | Signed APK over HTTPS or ADB | Private use; no store review or publication. |

### Why not a Chrome-installed PWA?

A PWA can receive push notifications through a service worker, but it does not have equivalent access to Android's alarm stream, system volume controls or native background playback services. It cannot reliably produce a prolonged alarm from a dormant state. A web page could be an optional sender later, but the receiver should be native.

### Why FCM rather than WebSockets, MQTT or polling?

FCM is a message courier, not a complete application backend. Google Play Services maintains a shared connection to Google's infrastructure. The Balarm backend addresses a message to a registered installation; the receiving app gets a callback and implements the alarm itself.

A custom socket or MQTT connection would need the client to remain reachable despite Android background restrictions. Polling trades latency against power usage. FCM avoids maintaining these mechanisms ourselves, is available without charge, and does not require Firestore, Firebase Authentication, Analytics or Cloud Functions. It is not a guarantee of delivery. See [FCM Android setup](https://firebase.google.com/docs/cloud-messaging/android/get-started), [message priority](https://firebase.google.com/docs/cloud-messaging/android-message-priority) and [pricing](https://firebase.google.com/products/cloud-messaging).

## 4. Backend and protocol

### Enrollment and identity

For M0, provision two test installations manually using separate random device credentials and their FCM registration identifiers. For M1, offer a one-time, short-lived pairing invitation (QR code or link) and require recipient confirmation. Keep device authentication separate from the FCM identifier; a routing address is not an authentication credential.

Use a high-entropy per-installation credential stored using Android Keystore-backed storage. Keep only its hash on the server. On reinstall, require re-enrollment. Support credential and pairing revocation. Avoid a shared API secret baked into the APK. Store the Firebase server credential exclusively on the server, with narrowly scoped access; use Application Default Credentials where practical.

Register or refresh the push identifier on enrollment, startup and SDK registration changes. Google's current Android documentation introduces Firebase Installation ID (FID) registration via `onRegistered()`; older SDKs use registration tokens and `onNewToken()`. Pin compatible client and server SDK versions, prefer the current FID flow, and prove targeted sending during M0. If the Python Admin SDK does not expose the needed FID field, use the supported FCM HTTP v1 API rather than treating an FID as an interchangeable legacy token. See [registration management](https://firebase.google.com/docs/cloud-messaging/manage-tokens).

### API surface

All endpoints use HTTPS. Except initial enrollment, every request authenticates its device. A device can access only its own registrations, pairings and relevant alarms.

| Method and path | Purpose |
|---|---|
| POST /devices/enroll | Exchange a one-time invitation for a device credential |
| PUT /devices/me/registration | Update the current push address and app/device metadata |
| POST /pairings | Create a short-lived pairing invitation |
| POST /pairings/{id}/accept | Accept and authorize a peer |
| DELETE /pairings/{id} | Revoke authorization |
| POST /alarms | Create and submit an alarm request (idempotency key required) |
| GET /alarms/{id} | Get current status and event timestamps |
| POST /alarms/{id}/events | Receiver reports receipt, playback, dismissal or failure |
| GET /health | Service health, without secrets or identifying data |
| GET /app/version | Optional later: release version and APK download metadata |

### Persistent state

Use migrations and a small relational schema:

- `devices`: ID, display name, credential hash, FCM address, registration version, platform/app version, last registration time, revocation time.
- `pairings`: two device IDs, consent status and revocation time.
- `alarms`: UUID, sender ID, recipient ID, idempotency key, issued/expires times, bounded duration, FCM submission ID, status.
- `alarm_events`: alarm ID, event ID, type, device timestamp, server receipt timestamp, optional error code and non-sensitive diagnostics.
- `invitations`: hashed one-time code, expiry and consumed time.

Use transactions and unique constraints to prevent duplicate requests and events. Keep alarm records for a limited period (proposed: 30 days); delete expired pairing invitations. Do not log full push addresses or credentials.

### Push payload

Send a **high-priority data-only message**, not a notification-only message: the receiver must execute its native playback logic, not merely display a standard notification.

All FCM data values are strings. Example:

```json
{
  "type": "ring",
  "schema_version": "1",
  "alarm_id": "6fa7c695-1df6-4c69-99ad-cf3c0f605680",
  "sender_id": "device-a",
  "recipient_id": "device-b",
  "issued_at": "2026-12-13T16:30:00Z",
  "expires_at": "2026-12-13T16:30:30Z",
  "duration_seconds": "60"
}
```

- FCM priority: high, with a user-visible alarm notification for genuine requests.
- Delivery TTL: initially 30 seconds, reduced to the remaining validity on retries. TTL limits queued delivery; the receiving app also checks the absolute expiration timestamp before starting audio.
- A short lifetime is intentional: prefer reporting a missed request over ringing much later. TTL zero is an alternative if immediate-or-discard behavior is preferred.
- Persist the alarm ID before playback to deduplicate across process restarts. Validate the recipient, authorized sender, schema, expiry and allowed duration; reject unknown or revoked peers. Keep the local authorization list synchronized and allow immediate local blocking.
- FCM authentication establishes trust in the sending project; keep that project and its sender credentials private. Optional later hardening: sign the command payload and verify a pinned server public key locally.
- The app decides the volume and maximum duration based on the recipient's local preferences, not arbitrary remote instructions.
- Do not make a blocking backend fetch a prerequisite for sounding a valid push. It creates an extra dependency and can consume the brief background execution window.

See [FCM message lifespan](https://firebase.google.com/docs/cloud-messaging/customize-messages/setting-message-lifespan) and [HTTP v1 message schema](https://firebase.google.com/docs/reference/fcm/rest/v1/projects.messages).

### Status and timeouts

```text
requested -> submitted -> received -> playback_started -> dismissed
                                         |                    
                                         +-> timed_out
                                         +-> playback_failed

requested/submitted -> submission_failed or no_confirmation (sender view)
```

- `submitted`: FCM accepted the message; not proof of delivery.
- `received`: recipient code processed the request.
- `playback_started`: playback API reports success; not proof of audible sound or human attention.
- `dismissed`: recipient took an explicit dismissal action; `timed_out` is distinct and is not human acknowledgement.
- `playback_failed`: recipient detected a permission, foreground service, configuration or audio error.
- After 5 seconds without playback confirmation, show a warning; after 10 seconds, show **Not confirmed** and offer a regular call. A missing acknowledgement is not definitive proof that playback failed. Keep accepting valid late events and distinguish expiry from a confirmed failure.

Poll the status endpoint roughly once per second while the sender is viewing the request, stopping at a terminal state or UI timeout. Use a monotonic clock for local elapsed time. Store events idempotently and handle callbacks arriving out of order; do not overwrite a terminal receiver outcome with an earlier status. Record and report server submission errors, retry ambiguous transient failures only within the request's lifetime, and reuse the same alarm ID. Persist unsent recipient events and retry asynchronously without blocking playback.

### Abuse prevention and concurrency

Only the paired device can initiate an alarm. Rate-limit requests (initial proposal: at most 3 per minute per recipient) and accept at most one active alarm per recipient. Do not stack audio players or extend a ringing session indefinitely with repeated requests. Duplicate delivery must not restart an alarm. Provide a local stop button, disable reception switch, and unpair action. A disabled receiver must remain disabled regardless of remote requests.

## 5. Android implementation

### Suggested modules

- `MainActivity`: pairing, send button, status, readiness and settings.
- `BalarmMessagingService`: FCM callback, registration changes, message validation and service dispatch.
- `AlarmForegroundService`: owns one alarm session, notification, playback and bounded timeout.
- `AlarmAudioController`: volume snapshot/restore, audio attributes, player lifecycle, routing diagnostics and optional vibration.
- `AlarmSessionStore`: durable deduplication and crash-recovery metadata.
- `BackendClient`: authenticated requests and event delivery.

Keep alarm lifecycle decisions in a small, testable state machine rather than inside UI components. Do not export internal alarm-start components to arbitrary apps. Notification actions should be explicit, immutable pending intents where appropriate.

### Receive and ring

1. FCM invokes `FirebaseMessagingService.onMessageReceived()`.
2. Validate and durably claim the request. Report receipt asynchronously.
3. Check actual delivered message priority; promptly request a `mediaPlayback` foreground service from the callback. High-priority delivery can qualify for a background-start exemption; catch `ForegroundServiceStartNotAllowedException` and `SecurityException` rather than assuming success.
4. The service immediately promotes itself to foreground with a visible alarm notification and Dismiss action. Do not perform lengthy initialization first.
5. Snapshot the existing alarm volume. Use the recipient's configured minimum volume if allowed, without changing ringtone or media volume.
6. Create a player for the bundled WAV asset, set `AudioAttributes.USAGE_ALARM` and `CONTENT_TYPE_SONIFICATION`, loop it and start playback. Add vibration if opted in. Request audio focus only where useful and permitted; test active calls and other audio sessions separately.
7. Report the playback result and maintain the local timeout using elapsed real time. The notification remains available while ringing.
8. On dismissal, timeout or failure, stop/release playback and vibration, release any wake lock or audio focus, restore volume when appropriate, remove the ongoing notification, and stop the service. Send the final event independently.

Do not automatically restart old sessions after an OS kill or reboot (`START_NOT_STICKY` is a sensible initial choice). Persist a volume recovery marker before changing system volume. Restore the original volume on normal teardown only if the current value is still the value set by Balarm, avoiding overwriting a user's adjustment. On later app startup reconcile an interrupted session, with a user-visible recovery option if ownership of the current setting is ambiguous. Hard process death may still leave volume changed; test and document this limitation.

### Permissions and OS behavior

| Permission / capability | Purpose and handling |
|---|---|
| INTERNET | Backend and push connectivity |
| POST_NOTIFICATIONS | Runtime permission on Android 13+; require for ready state and visible dismissal notification |
| FOREGROUND_SERVICE | Active alarm service |
| FOREGROUND_SERVICE_MEDIA_PLAYBACK | Required for the mediaPlayback service type on relevant Android versions |
| MODIFY_AUDIO_SETTINGS | Opt-in adjustment of alarm volume; may be restricted by system policy |
| VIBRATE | Optional haptic alert |
| WAKE_LOCK | If needed for playback; bounded to the active session only |
| SCHEDULE_EXACT_ALARM | User-granted special access; important for Android 17 alarm-audio exemption when targeting that OS |
| ACCESS_NOTIFICATION_POLICY | Optional, only if needed for a tested DND integration; not an unrestricted override |
| USE_FULL_SCREEN_INTENT | Optional later enhancement; check device authorization and OS rules, fall back to notification |

**Silent and vibrate:** ordinary ringtone settings are distinct from alarm audio. An alarm stream can remain audible when calls are muted. Test with ring volume zero and alarm volume zero independently.

**Do Not Disturb (DND):** not the same as silent mode. Configure the recipient's DND modes to allow alarms. Do not blindly disable DND globally; on Android 15+ targeting that OS, several notification-policy APIs affect app-specific Zen rules rather than directly replacing global policy. A channel bypass flag alone is not a guarantee for separate player audio. Treat an alarm-blocking DND mode as degraded readiness unless a tested, user-approved solution exists.

**Android 17:** current Android documentation describes background audio hardening. Background audio interactions require an eligible foreground service, with additional while-in-use capability rules for apps targeting Android 17. The exact-alarm permission plus `USAGE_ALARM` can qualify for an exemption to the latter rules. That does not remove the foreground-service startup restrictions or guarantee successful sound. Validate `canScheduleExactAlarms()` where applicable, and test granted and denied states; exact alarm permission is not the mechanism for receiving the push. Use the current target SDK rather than lowering it to avoid platform controls.

References: [foreground service start restrictions](https://developer.android.com/develop/background-work/services/fgs/restrictions-bg-start), [foreground service types](https://developer.android.com/about/versions/14/changes/fgs-types-required), [Android 17 audio changes](https://developer.android.com/about/versions/17/changes/bg-audio), [exact alarms](https://developer.android.com/develop/background-work/services/alarms), [Android 15 behavior changes](https://developer.android.com/about/versions/15/behavior-changes-15).

### Pixel and Samsung setup

Support a single APK; start with Android 14+ (proposed minimum SDK 34), testing the actual OS versions on the two phones and targeting the current SDK. Expand only if older devices are needed.

During enrollment, confirm notification and special-access permissions, check Google Play Services, verify local sound, and configure DND to allow alarms. Use system settings links rather than attempting to silently change permissions. If needed, ask the user to configure unrestricted battery usage. On Samsung, exclude Balarm from Sleeping/Deep sleeping apps and add it to **Never auto sleeping apps** under Battery > Background usage limits. Names vary by One UI version. See [Samsung application management](https://developer.samsung.com/mobile/app-management.html).

Do not assume that the virtual Pixel profile reproduces actual Pixel firmware or Samsung One UI policies. Treat Bluetooth/headphone routing, active calls and fixed-volume devices as open validation items. Initially prefer the normal alarm routing; if speaker-only behavior is necessary, investigate supported APIs and test on hardware. Never assume a communication-device routing API can force alarm audio to the speaker.

### Readiness screen

Show local checks (push registration, backend connectivity, notification permission/channel, exact-alarm access if relevant, current DND state, volume setting and power restrictions), last successful remote test, and instructions for fixing issues. A locally healthy configuration is not proof of remote deliverability. Avoid a perpetual heartbeat or high-priority background test pushes on the users' daily phones.

## 6. Automated test strategy

### Principles

Test the real path from the sender request through the backend and Google FCM, to Android's virtual audio output. Logs and status callbacks alone are insufficient: a playback API can report success while output is silent. An emulator can detect digital output and Android policy regressions, but not actual speaker loudness or manufacturer-specific behavior.

Separate deterministic tests from live-service tests so a transient cloud or network failure can be diagnosed rather than hidden. All live tests use a dedicated Firebase project and isolated test credentials. Never send CI alarms to enrolled personal phones.

### Layers

| Layer | Scope | Tools |
|---|---|---|
| Unit | Expiry, validation, deduplication, authorization, volume recovery decisions, state transitions | Kotlin unit tests; pytest |
| Backend integration | Real SQLite + API; fake push adapter for deterministic failure cases | pytest, FastAPI test client |
| Android component | Real service/audio path from controlled local test entry point; notification actions and cleanup | Instrumentation/UI Automator, emulator |
| End-to-end | Real backend, real FCM, release-like APK, externally observed audio | pytest, ADB, emulator gRPC |
| Hardware acceptance | Pixel, Samsung, Bluetooth, physical acoustics, extended idle and battery | ADB, physical devices, optional microphone |

Use a debug-only local test entry point for component tests, never present in a production build. For E2E, do not inject a local intent instead of FCM. Avoid keeping instrumentation or the app process running on the receiver while setting up a dormant-state test.

### Host and emulator setup

1. Install Android SDK command-line tools, platform-tools (ADB), emulator and Google APIs/Google Play system images for the supported OS versions. Use a hardware-accelerated host (KVM on Linux where supported). Pin emulator, SDK and image versions in CI.
2. Create a dedicated AVD per API level. Begin with Android 17 and the other OS version in use. Add 14–16 as needed. Use a fresh identity per independent emulator, not cloned snapshots containing the same FCM registration.
3. Run a test backend on a reachable HTTPS endpoint, with a dedicated SQLite database and FCM credentials. For local setup, consider `10.0.2.2` or ADB reverse for host access; use a trusted test TLS configuration. Avoid disabling TLS validation in release code.
4. Launch the emulator with audio enabled and gRPC bound to loopback. Example (verify flags/authentication against the pinned emulator build):

```bash
emulator -avd balarm_api_current \
  -no-window -no-snapshot \
  -grpc localhost:8556
adb wait-for-device
adb shell getprop sys.boot_completed
adb install -r app-test-release.apk
```

5. Open the app once, enroll the installation, grant agreed permissions and wait for push registration. Verify a baseline push and alarm before testing idle states.
6. Generate Python gRPC bindings from the matching emulator protocol definitions using `grpcio-tools`, or use an equivalent supported client. Protect gRPC/ADB control ports from network exposure; they allow privileged control of the emulator.
7. Capture logcat, emulator configuration, backend logs and virtual speaker audio per test. Use separate ports, device serials and test accounts for parallel runs.

References: [Android emulator gRPC documentation](https://developer.android.com/studio/run/emulator-console), [emulator controller protocol](https://android.googlesource.com/platform/hardware/google/aemu/+/36815ef31763c79dfc42b461e6ce35264ead08c4/protos/services/emulator-controller/emulator_controller.proto).

### Audio verification

The emulator controller exposes `streamAudio(AudioFormat)`, which streams virtual speaker audio packets. Use this as the primary end-to-end assertion, rather than querying `MediaPlayer.isPlaying`.

- Request a defined PCM format using the matching proto, for example mono 16-bit PCM at a supported sampling rate. Decode and resample as needed.
- Bundle a distinctive reference WAV in the app; use that same asset as the correlation template. Avoid matching mere noise or notification tones.
- Start capture before sending the request. Verify the capture stream with a baseline sound, including a headless-host smoke test. If capture is unavailable, use a host virtual audio sink as a fallback and classify missing capture as an infrastructure error, not a pass.
- Record send time with the host monotonic clock; detect onset with windowed normalized cross-correlation (or frequency-pattern matching) plus a minimum RMS threshold calibrated against a known audible emulator configuration.
- Verify signal presence over the expected interval, allowing intentional gaps in the alarm waveform. Verify signal disappearance after local dismissal or automatic timeout.
- Add negative controls: silence, unrelated notification sound, and a known muted output. Confirm the capture path actually reflects Android volume/DND changes; if it taps pre-volume audio, it cannot prove mute behavior and a different capture point is needed.
- Put explicit deadlines on gRPC reads: silence may mean no audio packets rather than a stream of zeros. Distinguish healthy silence from a broken capture connection. Record raw WAV and matching metrics on failure.

Virtual audio proves a signal exists at the capture point, not sound pressure in the real world. The test harness must not use the app's own playback report as its ground truth.

### ADB device-state controls

Use dedicated test devices. Example shell commands (package name is a placeholder):

```bash
PKG=com.example.balarm

# Force Doze with the simulated charger disconnected.
adb shell dumpsys battery unplug
adb shell dumpsys deviceidle force-idle
adb shell dumpsys deviceidle

# Standby buckets (test independently as well as combined with Doze).
adb shell am set-standby-bucket "$PKG" rare
adb shell am set-standby-bucket "$PKG" restricted

# Kill a background process without force-stopping the package.
adb shell am kill "$PKG"
adb shell pidof "$PKG"   # Expect no PID for killed-process case.

# Separate negative test: force-stop the package.
adb shell am force-stop "$PKG"

# Restore state. Explicitly launch app after a force-stop.
adb shell dumpsys deviceidle unforce
adb shell dumpsys battery reset
adb shell am set-standby-bucket "$PKG" active
```

Use UI Automator or supported ADB controls for lock screen, audio volume, DND, battery saver, networking and notification dismissal; verify each setting through OS diagnostics. Don't treat an ADB command's successful exit as proof that the requested state was reached. Do not interact with the receiver UI between entering Doze and sending the test push. Always restore test state in `finally`/fixture teardown. See [Android Doze testing guidance](https://developer.android.com/training/monitoring-device-state/doze-standby).

### Test matrix

| Case | Expected result | Level |
|---|---|---|
| Foreground; background; recent-app swipe; process killed | Audible alarm | E2E |
| Locked screen; screen off | Audible alarm and accessible stop action | E2E |
| Silent or vibrate; alarm volume nonzero | Audible alarm | E2E |
| Alarm volume zero; override enabled | Audible alarm; original volume restored | E2E |
| DND configured to allow alarms | Audible alarm | E2E |
| DND blocks alarms | No guaranteed sound; readiness warning/degraded result | E2E + hardware |
| Doze; rare/restricted buckets; standard battery saver | Validate desired alarm behavior; record failures by state | E2E |
| Extreme battery saver; Samsung deep sleep | Potentially unsupported; measure and document | Hardware |
| Locked + silent + Doze + dead process + zero alarm volume | Critical combined case: audible after proper setup | E2E |
| Notification or relevant exact-alarm access denied | Degraded readiness; no misleading success | E2E |
| FCM priority downgraded; service launch denied | Detect or time out honestly; no false delivery claim | Component + live observation |
| Wi-Fi to cellular transition; intermittent connection | Measure delay; confirm or expire, never stale-ring | E2E + hardware |
| Offline longer than TTL, then reconnect | No delayed alarm | E2E |
| Force-stopped application; powered-off phone | No delivery expected; sender sees not confirmed | E2E |
| Reboot then unlock | Re-registration as needed; audible on valid request | E2E |
| Reboot before first unlock | Out of MVP guarantee; test and document Direct Boot behavior | E2E + hardware |
| Duplicate FCM message / repeated HTTP request | Only one playback session; no timer extension | Component + E2E |
| Expired, malformed or unauthorized request | No alarm | Unit + component + E2E |
| Two concurrent send requests | One active session; deterministic result | Integration + E2E |
| Dismiss via notification; natural timeout | Audio stops; correct distinct terminal status | E2E |
| App killed during playback; user changes volume during alarm | Stop/recovery semantics; don't overwrite user's change | E2E + hardware |
| Backend ACK endpoint unavailable during ringing | Playback and local dismissal still work; eventual event retry | E2E |
| Push identifier rotates; app updated/reinstalled | Update routes or require re-enrollment as appropriate | Integration + E2E |
| Bluetooth headphones, car connection, active phone call | Verify routing and agreed behavior | Hardware |
| 8/24/72 hours without opening the app | Measure wake/delivery and battery behavior | Soak + hardware |

### Example pytest design

This is pseudocode defining harness interfaces to implement, not a ready-to-run test or an existing library.

```python
@pytest.mark.parametrize("state", [
    "background", "process_killed", "locked_silent",
    "doze", "zero_alarm_volume", "locked_silent_doze_killed_zero",
])
def test_remote_alarm(receiver, backend, audio_capture, state):
    receiver.reset_to_baseline()
    try:
        receiver.configure_and_verify(state)
        with audio_capture.open(receiver.serial) as audio:
            audio.require_healthy_capture()
            audio.assert_no_alarm_signal()
            t0 = time.monotonic()
            alarm_id = backend.trigger_alarm(receiver.id)
            onset = audio.wait_for_reference("alarm.wav", timeout=5)
            assert onset.host_time - t0 <= 5
            backend.wait_for_event(alarm_id, "playback_started", timeout=5)
            audio.assert_reference_present_for(seconds=2)
            receiver.dismiss_via_notification()
            audio.wait_for_alarm_to_stop(timeout=1)
            backend.wait_for_event(alarm_id, "dismissed", timeout=5)
            receiver.assert_volume_restored()
    finally:
        receiver.restore_baseline()
```

For a stronger test, launch two emulators and operate the sender's actual Ring button through UI Automator. A single receiver emulator plus the Python backend client is sufficient for most delivery tests. Use production-equivalent app and backend code, with different signing/configuration and test-only credentials. Record both backend-to-audio and full UI-to-audio latency when possible.

### Diagnostics and performance goals

Every request has a trace ID. Record sender initiation, API receipt, FCM acceptance, recipient callback, delivered/original priority, service start, playback start, first matching audio packet, dismissal and volume restoration. Record OS/build, device state, notification permissions, audio routing and specific exception/error codes. Avoid measuring cross-device intervals from unsynchronized wall clocks; use host timestamps for E2E and local monotonic clocks for within-device durations.

Proposed targets for supported, online and correctly configured devices (not measured results or service guarantees):

| Metric | Initial target |
|---|---|
| Successful audible alarm | >=99.9% in representative trials, aspirational |
| Median onset latency | <1 s |
| p95 onset latency | <3 s |
| p99 onset latency | <5 s |
| Stop after dismissal | <1 s |
| Duplicate or expired alarms | Zero |
| Additional idle battery drain | <1 percentage point/day, measure on hardware |

Report both conditional delivery (supported online states) and all-attempt outcomes; don't silently remove failures from statistics. Preserve counts and reasons for infrastructure failures. Report latency percentiles for successes together with deadline-miss rate. A zero-failure result from 100 independent trials bounds the failure rate only to about 3% at 95% confidence; around 3,000 independent zero-failure trials are needed to support a 0.1% upper bound. Correlated tests on one emulator are not equivalent to independent real-world trials.

### CI and long-running validation

- Every commit: unit tests, backend tests and Android build.
- Pull request: small emulator smoke suite including genuine FCM delivery, silent/locked and killed-process cases, audio onset and dismissal.
- Nightly: broader state combinations, permission failures, multiple OS versions and limited randomized repetitions. Respect FCM rate limits and avoid flooding; high-priority messages must generate genuine visible notifications. Use a stable test device over days to observe realistic priority and idle behavior.
- Before release: full regression suite, signed APK update test, physical Pixel and Samsung acceptance, including overnight inactivity and Bluetooth checks.
- Hardware soak: leave installed phones idle on battery with no debugger constantly attached, then test remotely. USB power and instrumentation can change power management. For repeatable physical audio verification use a host microphone at a fixed distance or an independent recorder, and correlate against the same reference WAV. Firebase Test Lab or a dedicated spare Samsung can supplement the local devices.

Artifacts on failure: JUnit/pytest results, logcat, backend trace, device state dumps, audio WAV and correlation/latency statistics. Keep failure retries visible rather than converting flaky first attempts into unqualified passes.

## 7. Deployment and operations

Use a small HTTPS-hosted FastAPI service, e.g. an existing VPS, one application process managed by systemd or a container, and SQLite on persistent storage. No Redis, queue broker, separate database or continuously running phone service for the MVP. Back up SQLite and keep server credentials out of source control. A synchronous bounded FCM send is sufficient initially; a durable outbox can be added if crash-safe dispatch becomes necessary. If dispatch outcome is ambiguous, reuse the same alarm ID and rely on deduplication rather than creating another request.

FCM itself is free; hosting is the main recurring expense (rough planning assumption: a few US dollars per month for a small VPS if no existing host is available, not a checked provider quote). CI/emulator runtime or physical test device services may cost extra.

### APK distribution

1. Create a release keystore and keep a secure backup. Configure Gradle release signing, a stable package name and incrementing `versionCode`.
2. Build `./gradlew assembleRelease`. Store the signed APK and SHA-256 digest as release artifacts.
3. Install via `adb install -r path/to/app-release.apk` or an HTTPS download in Chrome. Approve the per-source installation permission on the device. Samsung Auto Blocker may require a temporary user-approved exception; restore the security setting afterwards where appropriate.
4. Update with the same package name and signing key. Verify that pairing, settings and registration survive the update. A simple version endpoint plus download prompt is sufficient later; do not require silent installation.
5. Account for Android developer verification requirements as they expand. The limited-distribution account is intended for personal/hobby use, currently supports up to 50 authorized devices without the normal registration fee or government ID, and may require a per-device consent/authorization flow. Check regional enforcement and current instructions when distributing: [Android developer verification](https://developer.android.com/developer-verification/guides).

## 8. Implementation milestones

### M0 — de-risk the native alarm

- Create test Firebase project, provision one emulator and one physical phone, and implement registration.
- Minimal Python send script; no full UI or pairing API yet. Use test-only credentials and a single authorized sender.
- Implement data-message receiver, foreground playback service, local alarm asset, notification dismissal, expiry and bounded duration.
- Add basic acknowledgement/logging and prove audio capture using emulator gRPC.
- Automate foreground, background, killed-process, locked/silent, zero-volume and Doze cases. Confirm Android 17 permission behavior and real phone speaker output before investing in polish.

**Exit gate:** repeatable remote alarm with verified audio and dismissal on emulator, plus actual physical Pixel and Samsung validation for the intended configurations. Record any unsupported configurations explicitly.

### M1 — usable two-person MVP

- FastAPI backend and SQLite migrations; authenticated enrollment, consent, revocation and rate limits.
- Send/status UI, readiness/settings screen, local alarm controls, recovery logic and durable event/deduplication storage.
- Full release-like E2E suite and negative cases, signed private APK distribution and manual update test.

**Exit gate:** both people can use the app without a developer computer; neither can trigger an alarm after revocation; no stale or duplicate playback; missing confirmations are clearly visible.

### M2 — reliability hardening (only as needed)

- CI automation, expanded device matrix, long-idle tests, physical microphone harness and error reporting.
- Optional home-screen widget, Quick Settings tile, update prompt, full-screen presentation (if permitted), or sender web interface.
- Evaluate Bluetooth routing and pre-unlock Direct Boot support separately. Avoid adding persistent connectivity or more infrastructure without evidence of a need.

## 9. Open decisions and limitations

- Initial 30-second request expiry, 60-second alarm duration, volume floor, rate limit, SDK minimum and latency goals are proposed engineering defaults, not user-specified requirements. Confirm with both recipients and adjust after M0.
- Exact Android 17 background-audio behavior, FID targeting with the pinned Python stack, speaker routing and headless gRPC audio capture have been reviewed against documentation but not exercised in an implementation.
- DND, OEM power management, revoked permissions, device reboot before unlock, audio routing, OS updates and network connectivity can all affect delivery or audible playback. Sideloading does not waive these restrictions.
- FCM acceptance and app playback callbacks are not human acknowledgement. Even a passing emulator suite cannot establish emergency-grade reliability.
- If the requirement becomes guaranteed wake-up in life-critical circumstances, this architecture is not suitable; reassess transport, device controls, operational guarantees and applicable service terms.

## 10. Additional reference links

- [FCM priority and high-risk use restrictions](https://firebase.google.com/docs/cloud-messaging/customize-messages/setting-message-priority)
- [FCM delivery metrics](https://firebase.google.com/docs/cloud-messaging/understand-delivery)
- [FCM errors](https://firebase.google.com/docs/cloud-messaging/error-codes)
- [Firebase Android setup](https://firebase.google.com/docs/android/setup)
- [Android NotificationManager API](https://developer.android.com/reference/android/app/NotificationManager)
- [Firebase Test Lab](https://firebase.google.com/products/test-lab)

Documentation reviewed on 13 December 2026. Implementation examples and targets are proposals, not executed test results.
