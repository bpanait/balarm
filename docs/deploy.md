# Running Balarm on your droplet

This puts the Balarm server on your DigitalOcean droplet, next to whatever else already runs there.
It serves three things at one web address, for example `https://balarm.yourdomain.com`:

- the server the phones talk to;
- a download page for the app;
- a "Connect Balarm" page that hands a phone its personal link.

## What it will and won't do to the droplet

- **It looks before it changes anything.** `check.sh` only inspects the machine. `install.sh`
  prints its full plan and waits for your "y" before changing anything.
- **Other apps keep priority.** Balarm runs as its own user with lower CPU and disk priority
  than everything else. A hard memory cap of 192 MB stops it from ever squeezing other apps; it
  normally uses about 80 MB.
  The nightly backup runs at the lowest priority.
- **Your web server is shared, not replaced.** If Caddy or nginx already serves your other
  sites, Balarm is added as one more site. The new configuration is checked first and only then
  reloaded; a reload doesn't drop connections. If the check fails, the files are put back exactly
  as they were and nothing is reloaded.
- **Nothing else is upgraded or restarted, and the firewall is left alone.** If installing a
  needed package would upgrade something already on the machine, the installer stops and says
  so instead.
- **It can be removed cleanly.** `uninstall.sh` takes everything out again, including its
  site in your web server.

What it needs: Ubuntu 24.04 or newer, or Debian 12 or newer, about 50 MB of disk, and a free port
between 8100 and 8199 (only reachable from the droplet itself).

## Before you start

1. **A web address for it.** Pick a name such as `balarm.yourdomain.com`. At your domain's DNS
   provider, add an **A record** for it pointing at the droplet's IP address. It can take a
   few minutes to work.
   *No domain?* Use the free `sslip.io` service: `balarm.203-0-113-5.sslip.io` (your droplet's IP
   address with dashes) points at your droplet automatically.
2. **A Firebase project for real use**, separate from the `balarm-test` one the automatic tests
   use, so tests can never ring your phones. Do the same steps as for the test project (see the
   README's Firebase section), named for example `balarm`. Keep the two files it gives you:
   - `google-services.json`: goes into the app build (not onto the droplet);
   - the service-account key (a `.json` file): goes onto the droplet in step 3.
3. **A short SSH name for the droplet.** The commands below log in with `ssh balarm`. Set that up
   once on your computer by adding this to `~/.ssh/config` (create the file if it isn't there),
   with your droplet's IP address and login user:

   ```
   Host balarm
       HostName 203.0.113.5
       User you
   ```

   This keeps the droplet's address and login out of this public repository. Check it with
   `ssh balarm uptime`.

## Step 1: look (changes nothing)

Log in to the droplet (`ssh balarm`), then:

```sh
sudo git clone -b m0 https://github.com/bpanait/balarm /opt/balarm-src
sudo /opt/balarm-src/deploy/check.sh balarm.yourdomain.com
```

The report shows `[ok]`, `[warn]` or `[stop]` for each item: Python version, free memory and
disk, which program serves your websites, and whether the address points at the droplet.
If anything says `[stop]`, or names a web server it doesn't support, send me the output and I'll
adjust things for your machine. Caddy and nginx are supported. If nothing serves websites yet, the
installer adds Caddy.

## Step 2: install

```sh
sudo /opt/balarm-src/deploy/install.sh balarm.yourdomain.com
```

Read the plan it prints and answer `y`. It takes a minute or two.

## Step 3: give it the Firebase key

From **your computer** (not the droplet), copy the key file up:

```sh
scp path/to/the-key.json balarm:/tmp/fcm-key.json
```

Then **on the droplet**:

```sh
sudo install -m 0640 -o root -g balarm /tmp/fcm-key.json /etc/balarm/fcm-service-account.json
sudo rm /tmp/fcm-key.json
sudo systemctl start balarm
```

Check it: open `https://balarm.yourdomain.com/health` in a browser. It should show
`{"status":"ok",...}`. The first time, the certificate can take a minute.

## Step 4: build the app and put it on the download page

The phones need the app built with your **production** Firebase project and signed with **your own
key**. Android only installs an update over the app if it is signed with the same key, so this key
is for keeps.

**Once: make the signing key** (on your computer, in a folder outside the repository):

```sh
mkdir -p ~/balarm-release-key && cd ~/balarm-release-key
keytool -genkeypair -storetype PKCS12 -keystore balarm-release.p12 -alias balarm \
  -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=Balarm"
```

It asks for a password. Keep the `.p12` file **and** the password somewhere safe, such as your
password manager. If you lose either, you can't update the app any more: you would have to
uninstall it on both phones, install a new one and pair again.

**Once: give GitHub what the build needs**, as repository secrets (with the GitHub CLI, from the
folder holding the files; or paste them under **Settings → Secrets and variables → Actions**):

```sh
gh secret set FIREBASE_PROD_GOOGLE_SERVICES_JSON -R bpanait/balarm < google-services.json
base64 -i balarm-release.p12 | gh secret set BALARM_KEYSTORE_BASE64 -R bpanait/balarm
gh secret set BALARM_KEYSTORE_PASSWORD -R bpanait/balarm    # type the password when asked
gh secret set BALARM_KEY_ALIAS -R bpanait/balarm --body balarm
```

The `google-services.json` here is the **production** project's, not the test one. The build
refuses the test project's, and a file made for another app.

**Each release:** push a version tag from your checkout of `m0` (each release needs a higher
number):

```sh
git pull && git tag v0.1.0 && git push origin v0.1.0
```

That starts **Actions → Signed app**. A few minutes later the run offers `balarm-0.1.0` to
download (a zip holding the APK and its checksum), also with
`gh run download -R bpanait/balarm -n balarm-0.1.0`. Its summary shows the signing certificate's fingerprint: it must be the same for
every release. Then copy the APK up and publish it:

```sh
scp balarm-0.1.0.apk balarm:/tmp/
ssh balarm "sudo /opt/balarm-src/deploy/publish-apk.sh /tmp/balarm-0.1.0.apk 0.1.0 && rm /tmp/balarm-0.1.0.apk"
```

The download page at `https://balarm.yourdomain.com/` then offers it, with its SHA-256 checksum.
Install it on both phones: open the page in Chrome, download, and allow Chrome to install apps
when asked. On a Samsung, **Auto Blocker** (Settings → Security and privacy) may block it: turn it
off for the install, then back on. Updates install the same way, over the old app, and keep the
pairing and settings.

## Step 5: set up the phones

Only the first phone needs the droplet. Make a one-time setup link:

```sh
sudo balarm-admin invite
```

Send the `https://…/pair#…` link it prints to the first phone (any messaging app) and open it
there. Balarm asks for a name for the phone, such as "Alex's phone", and sets it up. The link
works once, for 24 hours (`--hours 2` for less).

Then, on that phone, open Balarm and tap **Invite someone**. The second phone either scans the QR
code with its camera, or opens the link sent with **Share link**. Its owner names their phone and
taps **Set up**. Each phone can now ring the other. An invitation from the app works once, for 10
minutes.

Either person can tap **Unpair** next to the other's name at any time. Their phone stops accepting
alarms from the other at once, even offline, and the server stops sending them as soon as it hears.

## Everyday use

| To… | Run on the droplet |
|---|---|
| See the phones (their IDs, names, and whether they're registered) | `sudo balarm-admin list-devices` |
| Ring a phone (until the app's Ring button exists) | `sudo balarm-admin send --from <id> --to <id> --watch 90`, with IDs from `list-devices` |
| Set up a phone again (lost, reset, reinstalled) | `sudo balarm-admin invite`, or an invitation from the other phone's app |
| See the server's log | `sudo journalctl -u balarm -n 100` |
| Update to the newest code | `sudo /opt/balarm-src/deploy/update.sh` (only Balarm restarts, for a couple of seconds) |
| Remove Balarm (keeps its data) | `sudo /opt/balarm-src/deploy/uninstall.sh` |
| Remove Balarm and all its data | `sudo /opt/balarm-src/deploy/uninstall.sh --purge` |

**Backups.** Every night at about 03:30 the database is copied to `/var/lib/balarm/backups`,
keeping the last 14 copies. Each copy is a few MB at most. Those copies are on the same droplet,
so also keep one elsewhere now and then, or turn on DigitalOcean's droplet backups. To copy the
newest one to your computer, run this on your computer:

```sh
ssh balarm "sudo sh -c 'cat \$(ls -1 /var/lib/balarm/backups/*.db | tail -n 1)'" > balarm-backup.db
```

(If `sudo` asks for a password over `ssh`, log in and copy it to your home folder first.)

## Where things are

| What | Where |
|---|---|
| Settings (port, address) and the Firebase key | `/etc/balarm/` (readable by root and Balarm only) |
| Database and backups | `/var/lib/balarm/` |
| The server program, in its own Python environment | `/opt/balarm/venv/` |
| Download and connect pages, the app file | `/srv/balarm/www/` |
| Services | `balarm.service`, `balarm-maintenance.timer` |
| Web server site | Caddy: `/etc/caddy/balarm.caddy` plus one `import` line in `/etc/caddy/Caddyfile`; nginx: `balarm.conf` in its sites folder |

## If something goes wrong

- **`/health` doesn't load:** check that the address points at the droplet (`check.sh` says so),
  then `sudo journalctl -u balarm -n 50` and, for Caddy, `sudo journalctl -u caddy -n 50`.
  If you use a DigitalOcean cloud firewall, it must allow ports 80 and 443.
- **"Balarm did not answer":** usually the Firebase key is missing or unreadable; redo step 3.
- **The installer stopped because a package would be upgraded:** nothing was changed. Those
  upgrades are usually security fixes; apply them when convenient, then run the installer again.
- **Your web server rejected the configuration:** nothing was changed or reloaded. The message
  shows why, for example another site already using the same address.
