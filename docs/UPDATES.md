# Automatic updates

Every EasyHotSpot box updates itself straight from this repository (`bfoon/EasyHotSpot_Network`, branch `master`).

## Where updates come from (locked)

The source is set in the code — `engine/update_source.py` (`REPO`, `BRANCH`) — and nowhere else. The Updates page
neither shows nor changes it; the web app only *asks* the root agent to download, and the agent (and the root updater
after it) refuses any repository but this one. So no page, and nothing that took over the web app, can point a box at
other code.

Only the developer moves it:

* **Every box:** change `REPO` / `BRANCH` in `engine/update_source.py` and push to the current branch. Boxes install
  that commit like any other update and follow the new place from their next check. Keep the old branch on a commit
  that carries the change until the fleet has moved — TapTap's *Platform › EasyHotSpot boxes* shows which boxes run it.
* **One box** (a developer's test box): add to `/etc/easyhotspot/ehs.env` (root-only) and restart the services:

      EHS_UPDATE_REPO=owner/name
      EHS_UPDATE_BRANCH=next
      EHS_UPDATE_TOKEN=github_pat_…        # only for a private repository

      sudo systemctl restart ehs-agent ehs-web ehs-worker ehs-beat

  That box then shows a *Developer source* card on *System → Updates* (with the release-tag help below), and
  `ehs update status` names the source. Remove the lines and restart to follow the official source again.

Older settings (repository, branch, token saved on the page) are reset by migration `updates.0002_locked_source`.

## What a box does

1. **Checks** GitHub every few hours (default 6) for the newest commit on the branch.
2. **Downloads** it by its exact commit ID into a folder only root can write, and checks that every
   Python file compiles. It also works out what the update touches: new migrations, new Python
   packages, firewall or agent code.

   **Only what changed travels.** The box asks GitHub for the commit's file list (one small request), keeps
   every file it already has with the same git hash, and downloads only the others — one file at a time
   from `raw.githubusercontent.com` (or the API for a mirror), each checked against its git hash. A broken
   connection costs only the file it was on: it is fetched again, with longer pauses, and files that
   arrived are kept for the next try. A typical update is a few hundred KB instead of the whole ~3.5 MB
   archive, which a slow line that drops long connections may never finish. The repository's
   `.gitattributes` line endings are applied, so the result is identical to GitHub's archive. When the
   file list can't be had (a mirror without it, a private repository without a token), the box downloads
   the archive as before.
3. **Installs** at the maintenance time (default **04:00**, box time), or when an admin presses
   *Install & restart now*, or with `ehs update install`:
   - **Preflight:** checks the disk space and runs Django's own check of the new code. A failure
     here changes nothing.
   - **Snapshot:** saves the current code and the PostgreSQL database for a rollback.
   - **Install:** syncs the code, installs new Python packages, updates the commands and systemd
     units, runs the **database migrations** and collects the static files.
   - **Restart:** restarts the services (customers stay online) or reboots the box.
   - **Self-test:** checks the services, the agent, `/healthz`, **pending migrations (applied
     again if any)**, Django's check, the captive portal, the firewall and DHCP/DNS. If the
     update changed firewall or agent code, it re-applies the network configuration first.
   - **Automatic rollback:** if any step after the snapshot fails, the code and the database
     are restored, the old version restarts and the admins are alerted.
4. **Reports:** the page shows each step with timings and the full log. *Monitoring & alerts*
   gets a note for every update: available, installed, failed or rolled back.

## Marking a release (commit message tags)

| Tag in the commit message | Effect |
|---|---|
| *(none)* | Normal: downloaded, installed at the maintenance time |
| `[urgent]` `[immediate]` `[hotfix]` | Downloaded at once; admins see *Update needs a restart* and can restart now; otherwise it installs at the maintenance time |
| `[security]` | The same, shown as a security fix |
| `[reboot]` | Reboot the whole box instead of restarting services; a boot-time service finishes and self-tests the update |
| `[skip update]` / `[no update]` | Not offered to boxes (work in progress) |

If any commit in the range is urgent, the whole update is treated as urgent.

You can also put an `update.json` at the top of the repository for a release
(remove or change it for the next one):

```json
{"urgency": "security", "restart": "services", "title": "Portal hardening", "notes": "What admins should know."}
```

## Rules for code that ships this way

- Migrations must be safe to run on a live box. Schema and data changes go in separate
  migrations, as PostgreSQL requires.
- `requirements.txt` changes are installed before the preflight check (additively), so a new
  package is available when the new code is checked.
- `packaging/ehs-updater.py` is the updater itself. Each release installs the *next* one with
  the updater it carries, so a fix to the updater takes effect from the update after it.
- Keep `manage.py check` clean: a failing check stops an update before anything changes.

## Commands on the box

```
ehs update status          what is installed, what is new, what the updater is doing
ehs update check           ask GitHub now
ehs update download        download the newest version (no install)
ehs update install --wait  install now and follow it (add --reboot to reboot)
ehs update rollback        back to the code + database before the last update
ehs update history | log   past runs, and the last run's log
ehs update mode auto|download|notify|off
ehs refresh                finish a hand update (as root): units, packages, migrations, restart, self-test
```

## Updating by hand (git pull / git am)

Every update finishes the same way, whether it came from the web page or from git:

1. systemd unit files copied from `packaging/systemd/` + `daemon-reload`
2. Python packages, when `requirements.txt` changed
3. services the enabled modules need are enabled (`ehs-radius` when the MikroTik controller is on)
4. migrations + static files
5. restart (agent first), then the self-test — services, agent, web, portal, firewall, DHCP and, with
   MikroTik routers, the RADIUS service answering logins

In-app updates do this by themselves; a failed self-test rolls the update back. For git:

```
cd /opt/easyhotspot && git pull          # or: git am ~/some.patch
```

The box's git hooks (`post-merge`, and `post-applypatch` after the last patch) run **`ehs refresh`** for
you. Run it yourself after copying files by hand, or the first time on a box that doesn't have the hooks
yet (`python3 /opt/easyhotspot/packaging/ehs-updater.py refresh` if `ehs refresh` isn't known yet).
A refresh has no snapshot — the code is already in place — and leaves its log in
`/var/lib/easyhotspot-updates/logs/`.

Files: `/opt/easyhotspot/RELEASE.json` (the installed commit) and `/var/lib/easyhotspot-updates/`
(status, logs, the staged download, and the last 3 snapshots in `rollback/`, readable by root only).
A private repository needs a GitHub token: `EHS_UPDATE_TOKEN` in `/etc/easyhotspot/ehs.env` (root-only — the agent
writes it where only the updater reads it). `EHS_UPDATE_API` in the same file points the box at a mirror or GitHub
Enterprise.

Every box also tells TapTap whether it is up to date (its fleet check-in, `apps/taptap/fleet.py`): the commit it runs,
the newest one it knows and its updater's state. TapTap support can ask a box to check now; the box still asks only
its own source.

## From the box's own screen or SSH

Console menu → **18) Update EasyHotSpot**: check and install the newest version (its changes are shown
first, then every step of the install scrolls by — snapshot, code, packages, migrations, restart,
self-test), see what is installed or waiting, finish an update made with git, roll back, read the log and
history, and watch MikroTik logins for a minute.

Over SSH the same is one command: `ehs update now` (add `--yes` to skip the question, `--reboot` to
reboot instead of restarting services). `ehs update refresh` finishes a hand update through the agent,
so it works without root as well.
