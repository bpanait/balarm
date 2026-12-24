# Real-phone checklist (M0)

The automatic tests prove the alarm on a virtual phone. This checklist proves it on the two real
phones, which can behave differently: real speakers, Samsung's battery management, real networks,
Do Not Disturb, Bluetooth. Step one of the plan (M0) is done when every **core** case below works
on both phones.

You need: both phones with the app installed and connected (see [deploy.md](deploy.md)), the
droplet, and somewhere a loud alarm won't bother anyone. Allow about an hour per phone for the
core cases, plus a quiet evening or night for the idle cases.

## 1. Prepare each phone

1. Note the model and software version: **Settings → About phone** (on Samsung also **Software
   information → One UI version**).
2. Open Balarm. In the **Readiness** list, every line should look healthy. Tap the buttons below
   the list to fix any that don't:

   | Line | Healthy looks like | Fix with |
   |---|---|---|
   | Set up | the phone's name and your server | open a setup link or an invitation ([deploy.md](deploy.md), step 5) |
   | Paired | "Can be rung by" the other phone | **Invite someone** on one phone, open it on the other |
   | Notifications | Allowed | **Allow notifications** |
   | Alarms & reminders | Granted | **Alarms & reminders access** |
   | Battery | Unrestricted | **Battery settings** → choose *Unrestricted* |
   | Do Not Disturb | Off, or "On, alarms allowed" | **Do Not Disturb settings** → allow alarms |
   | Push registration | shows an address, not "No FCM registration yet" | wait a minute, then **Refresh** |
   | Status reports | no error | **Refresh** |
   | Reception | On | — |

3. **Samsung only:** **Settings → Battery → Background usage limits**. Make sure Balarm is *not*
   in *Sleeping apps* or *Deep sleeping apps*, and add it to **Never auto sleeping apps**. The
   menu names vary a little between One UI versions.
4. Tap **Test alarm locally**. You should hear it from the phone's speaker, and **Stop alarm**
   should silence it.

## 2. How to ring a phone

**From the other phone:** open Balarm and press and hold **Ring <name>** for a second. A status
screen follows the request: *Sent* → *got it* → *Ringing on …* → *Dismissed* or *Nobody dismissed
it*. If nothing comes back for 5 seconds it says *Still waiting…*, and after 10 seconds *Not
confirmed* (it keeps checking, in case the report is only late). The alarm rings for 1 minute
unless dismissed; each phone can change that, and its loudness, in **Settings**.

**From the droplet**, when you want a shorter alarm or to see every detail: find the two phones'
IDs (they start with `d-`) with `sudo balarm-admin list-devices`, then ring the Samsung from the
Pixel (swap the IDs to ring the Pixel):

```sh
sudo balarm-admin send --from <pixel-id> --to <samsung-id> --duration 20 --watch 40
```

It prints the request, then each change of status: `submitted` (sent to Google), `received` (the
phone got it), `playback_started` (the phone says it is ringing), then `dismissed` or `timed_out`.
For each case, write down:
- whether you **heard** it (the phone's own report is not enough);
- roughly **how many seconds** after pressing Ring (or Enter) it started;
- the **last status**.

Wait until one alarm has finished before sending the next: the server allows at most 3 alarms a
minute to the same phone.

## 3. Core cases

Copy this table and fill it in. ✅ heard it, ❌ silent, ⚠️ heard it but late (note the seconds).

| # | Case | How to set it up | Expected | Pixel | Samsung |
|---|---|---|---|---|---|
| 1 | App open | Balarm on screen | Rings | | |
| 2 | In the background | Press Home | Rings | | |
| 3 | Swiped away | Open recent apps, swipe Balarm away | Rings | | |
| 4 | Locked, screen off | Lock the phone, wait 1 minute | Rings; **Dismiss** reachable on the lock screen | | |
| 5 | Silent mode | Ringer on mute (and separately on vibrate) | Rings | | |
| 6 | Alarm volume turned down | Turn the *alarm* volume all the way down (many phones stop one step above zero) | Rings at a clearly audible level; afterwards the alarm volume is back where you set it | | |
| 7 | Do Not Disturb, alarms allowed | Turn DND on with alarms allowed | Rings | | |
| 8 | Battery saver | Turn on the normal battery saver | Rings | | |
| 9 | Idle for an hour | Screen off, unplugged, untouched on a table for at least 1 hour (this lets Android's deep sleep, "Doze", kick in) | Rings | | |
| 10 | Everything at once | Locked, silent, alarm volume zero, Balarm swiped away, idle for 1 hour | Rings | | |
| 11 | Dismiss | Ring it, tap **Dismiss** in the notification | Stops within about 1 second; status `dismissed` | | |
| 12 | Runs out | Ring with `--duration 60`, don't touch it | Rings 60 seconds, then stops by itself; status `timed_out` | | |
| 13 | Mobile data only | Wi-Fi off | Rings | | |
| 14 | Offline too long | Airplane mode on; send; wait 1 minute; airplane mode off | Must **not** ring later; `balarm-admin status` shows `"sender_view": "no_confirmation"` | | |
| 15 | After a restart | Restart the phone, unlock it once, wait 2 minutes | Rings | | |
| 16 | Force-stopped | **Settings → Apps → Balarm → Force stop** | Does not ring (Android blocks force-stopped apps); shows `no_confirmation` like case 14. Then open Balarm once: rings again | | |

## 4. Things only real phones can show (note what happens; no pass/fail)

| # | Case | What to note | Pixel | Samsung |
|---|---|---|---|---|
| 17 | Do Not Disturb blocking alarms | Does it ring? Does the readiness screen warn? | | |
| 18 | Bluetooth headphones or car connected | Where does the sound come out? | | |
| 19 | During a phone call | What happens to the call and the alarm? | | |
| 20 | Music playing | Does the alarm play over it? Does the music come back? | | |
| 21 | Changing the alarm volume while it rings | Afterwards, is your new setting kept? (It should be: Balarm only puts back a volume it set itself) | | |
| 22 | Extreme battery saver / Samsung *Maximum power saving* | Does it ring at all? (Likely not; that's fine to record) | | |
| 23 | A day without opening the app | After 24 hours untouched, does it still ring? | | |

## 5. When you're done

Send me the filled tables, each phone's model and software versions, and for anything ❌ or
⚠️: the time it happened and the output of `sudo balarm-admin status <alarm id>` (the id is in
the `send` output). I'll turn failures into fixes or into a written "not supported" note,
as the plan asks.
