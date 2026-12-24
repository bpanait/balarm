# Balarm

A private two-person Android app: one button makes the other phone sound an alarm, even when it is
on silent. See [docs/design.md](docs/design.md) for the full design.

> Balarm is a best-effort attention request, **not** a safety or emergency system. Push delivery is
> not guaranteed, and FCM's terms prohibit high-risk uses. In an emergency, call emergency services.

**Status: M1 (usable two-person app), app features done.** On the emulator, every feature below
passes end-to-end on GitHub Actions. Still to do: the real-phone checks (M0 exit gate), signed builds
for real installs, the droplet install and an update test on the phones.

What the app does:
- **Pairing:** a one-time setup link from the server for the first phone. After that, **Invite
  someone** (QR code or link, valid 10 minutes, single use), and **Unpair** from either side.
- **Ringing:** hold **Ring <name>** for a second. A status screen follows it live: sent, got it,
  ringing, dismissed or ran out. It warns when the other phone hasn't confirmed after 5 and
  10 seconds, and never claims anyone heard the alarm.
- **Receiving:** a looping alarm-usage sound with a Dismiss notification, even on silent or with
  the alarm volume at zero. Expired, duplicate or unpaired requests never ring.
- **Settings**, per phone: receive alarms on/off, loudness floor, vibration, and how long it rings
  at most.
- **Readiness checks**, with links to fix each problem.

## Layout

| Path | What |
|---|---|
| `android/` | Kotlin app (min SDK 34, target SDK 37). Pairing, Ring button and live status, FCM receiver, foreground alarm service, settings, readiness checks. |
| `backend/` | FastAPI + SQLite. Devices, invitations and pairings, alarm requests, FCM HTTP v1 dispatch, receiver events. |
| `e2e/` | Python harness: emulator control over ADB, Android's playback record, virtual-speaker capture over emulator gRPC, alarm recognition by its sounds, and "virtual" phones the harness plays over the API. |
| `tools/make_alarm_wav.py` | Generates the alarm sound (the harness recognizes its sweeps and tones). |
| `scripts/install-android-sdk.sh` | Installs the SDK packages used locally and in CI. |
| `scripts/start-emulator.sh` | Creates the E2E AVD and boots it headless with bounded waits (CI). |
| `deploy/` | Server install on a shared VPS: check, install, update, uninstall; systemd units with resource caps; Caddy or nginx site; download, invitation and enrollment pages. |
| `docs/deploy.md` | Step-by-step guide to running the server on the droplet, and building the signed app for the phones. |
| `docs/phone-checklist.md` | Manual checks on the real Pixel and Samsung (M0 exit gate). |

## Tests

| Suite | Where | Command |
|---|---|---|
| Backend unit/integration | anywhere | `cd backend && pip install -e '.[test]' && pytest` |
| Android unit (JVM) | anywhere with the SDK | `cd android && ./gradlew :app:testDebugUnitTest` |
| Harness, offline (signal detection, fake emulator gRPC) | anywhere | `cd e2e && pip install -r requirements.txt -e ../backend && pytest unit` |
| Emulator E2E (real FCM, real audio capture) | a KVM host, e.g. GitHub Actions | workflow **E2E (emulator)**, or `pytest device` next to a running emulator |

Each E2E alarm test checks three things, none of them the app's own report of itself:

1. **Android's playback record** (`dumpsys audio`): Balarm is playing an alarm-usage sound, Android
   has not muted it, and the alarm volume is above zero. Afterwards, nothing of Balarm's is playing.
2. **The sound**: the emulator's virtual speaker carries the alarm's four sounds (rising sweep, two
   tones, falling sweep) in order. Recognition ignores pauses and timing wobble, because the
   emulator's audio stutters on CI runners; it is tested offline on real CI captures in
   `e2e/unit/test_hearing.py`.
3. **Timing** from when the sound starts and stops: it stops within 1 s of Dismiss, and rings for
   its full duration otherwise.

A waveform match score is recorded as a diagnostic of audio quality only. A broken capture path is
reported as an infrastructure **error**, not a pass.
Local-alarm tests run without Firebase; the remote-alarm tests are skipped until the secrets below exist.
The phone reaches the test backend over `adb reverse` (`127.0.0.1` on the phone): on GitHub's
runners its connections to the emulator's host alias `10.0.2.2` timed out. One consequence: the
phone's status reports to the test backend travel over loopback, which Doze does not restrict, so
the Doze tests prove the alarm rings but not that those reports get out during Doze.

The E2E workflow runs on pushes that touch the app, backend or harness, and on demand (**Actions →
E2E (emulator) → Run workflow**, with an optional `pytest -k` filter). `scripts/start-emulator.sh` boots the emulator with
bounded waits and prints its log if it exits or stalls.

## Firebase test project (needed for the FCM tests)

Use a dedicated test project; never point CI at the phones you use day to day.

1. In the [Firebase console](https://console.firebase.google.com/), create a project (e.g. `balarm-test`). Analytics is not needed.
2. Add an Android app with package name `io.github.bpanait.balarm`. Download `google-services.json`.
3. In the project's Google Cloud console, open **IAM & Admin → Service accounts**, create `balarm-ci-sender`,
   give it the role **Firebase Cloud Messaging API Admin**, then **Keys → Add key → JSON**.
4. Add two repository secrets (**Settings → Secrets and variables → Actions**):
   - `FIREBASE_GOOGLE_SERVICES_JSON`: the contents of `google-services.json`
   - `FIREBASE_SERVICE_ACCOUNT_JSON`: the contents of the key file

   or with the GitHub CLI: `gh secret set FIREBASE_SERVICE_ACCOUNT_JSON < key.json`.
5. Delete the downloaded key file. Neither file is ever committed (`.gitignore` blocks both).

## Running it for real

[docs/deploy.md](docs/deploy.md) installs the server on a droplet that already runs other apps,
without disturbing them. Phones are set up with one-time invitations: `balarm-admin invite` prints a
setup link for the first phone, and that phone's **Invite someone** shows a QR code and a share link
for the second (each works once, for 10 minutes). Opening one sets the phone up and pairs it with the
inviter in one step. Links come both as `balarm://pair?…` and as an `https://…/pair#…` page link
that messaging apps and camera QR scanners can open; the code stays in the part after `#`, which
browsers never send to the server. Either person can unpair at any time. The app's readiness screen
lists what still needs fixing (notifications, Alarms & reminders access, Do Not Disturb, battery
restrictions). Then work through [docs/phone-checklist.md](docs/phone-checklist.md) on both phones.

`balarm-admin create-device` (a link that carries the device's long-lived credential) still exists
for the E2E suite and for troubleshooting.
