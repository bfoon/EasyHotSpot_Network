---
title: Backup & disaster recovery
icon: bi-safe2
summary: The office's backup server — this box and every computer, server and NAS, on disks, shares, SFTP or a partner box; deduplicated, sealed, checked every night and proven by restore drills.
pages: /vault/
---

The box backs itself up **and** everything else in the office, and it can keep a second copy on another
EasyHotSpot box somewhere else. Open [[Backup & recovery › Overview]]: the ring shows how ready you are for a
disaster, and the list beside it says what is still missing.

## Protect the box in one click {#vault-start}
<!-- pages: /vault/ /system/modules/ · keys: backup start first disaster recovery readiness score ring protect one click vault 3-2-1 -->

1. On [[Backup & recovery › Overview]] press **Protect this box now**, choose a password and press
   **Create and run**.
2. **Write down the recovery key** that appears. With the password forgotten and the box lost, it is the only way
   to open the backups. It is shown once.
3. Add a place somewhere else (see [Where backups are kept](help:vault-destinations)) — a copy on the box's own disk does not survive a
   fire or a theft.

The ring counts six things: the box is backed up daily, a copy lives elsewhere, recovery keys are written down,
repositories were checked this week, a restore was really tried this week, and no job is late.

> **Tip:** The 3-2-1 rule: 3 copies, on 2 kinds of storage, 1 somewhere else. A USB disk plus a partner box does it.

## Where backups are kept {#vault-destinations}
<!-- pages: /vault/destinations/ · keys: destination usb disk nas windows share smb nfs sftp ssh folder repository second copy mirror offsite encryption aes dedup deduplication compress zstd recovery key password immutable -->

[[Backup & recovery › Destinations & copies]] › **Add a destination**:

- **USB / internal disk** — plug it in; tick *Erase and format* for a new disk.
- **Windows share / NAS** — `//nas/backups` with a user and password, or an NFS export `nas:/volume1/backups`.
- **SFTP / SSH server** — any Linux server or hosting space.
- **Partner EasyHotSpot box** — see [Partner boxes](help:vault-partner).
- **Folder on the box** — fast restores; never the only copy.

Every destination holds a *repository*. Before anything is written or sent, the box cuts files into pieces,
keeps only pieces it has never stored (**deduplication** — across files, days and computers), compresses them
and **seals them with AES-256**. A stolen disk, a NAS administrator or a partner box sees only sealed packs.

**A second copy:** *Actions › Add a second copy of it* copies the sealed repository to another destination after
every backup — only new packs travel. The copy opens on its own with the same password or recovery key.

*Actions* also has **Check everything now** (reads every pack back and verifies every piece), **Clean up**
(gives the room of deleted snapshots back) and **New recovery key**.

## Jobs: what, where, when, how long {#vault-jobs}
<!-- pages: /vault/jobs/ · keys: job schedule full incremental partial differential daily hourly weekly monthly interval keep retention gfs exclude skip folder sources files cctv code plugged in usb -->

A job says **what** to back up, **where**, **when**, and **what to keep**. [[Backup & recovery › Backup jobs]] ›
**New job**.

- **What:** the box itself (settings, database, keys), its other data, the File server, CCTV recordings (only
  evidence, or all), every code repository, and any folders. A job with a few of these is a *partial* backup.
- **When:** by hand, every N minutes, hourly, on chosen days at a time, monthly — and *when its USB disk is
  plugged in* for a disk you take home.
- **Keep:** the last N, plus hourly / daily / weekly / monthly / yearly ones. Snapshots on **hold** are never
  removed automatically.

**Full and incremental.** Every backup is a complete picture: restoring needs only that one snapshot. A normal
run reads only files that changed (*incremental*) and stores only new pieces. A **full** run (the arrow next to
▶, or automatically every N days) reads every file again to be certain — it still stores only what is new.

## The office's computers, servers and NAS {#vault-computers}
<!-- pages: /vault/computers/ · keys: computer pc laptop windows mac linux server client agent ehs-backup.py token shared folder ssh database dump mysqldump pg_dump office backup server workstation -->

[[Backup & recovery › Computers & servers]] › **Add a computer or server**. Three ways:

- **Backup client on it** (Windows, Mac, Linux) — see [Installing the backup client](help:vault-client). From
  then on the computer asks the box every 15 minutes whether a backup is due and sends only files that changed.
  Folders, what to skip and the schedule are chosen on the box.
- **The box reads its shared folder** — for Windows PCs and NAS boxes without installing anything. The share is
  mounted read-only.
- **The box reads it over SSH** — for Linux servers. Add *commands whose output is kept as a file*, for example
  `shop.sql = mysqldump --single-transaction shop`, to back up a running database safely.

> **Tip:** Files that a program holds open and locked (Outlook's mailbox, a running database) are skipped and
> listed in the run's log. Close the program on a schedule, or dump the database to a file first.

## Installing the backup client {#vault-client}
<!-- pages: /vault/computers/ · keys: install client setup windows bat cmd powershell python missing winget py launcher WindowsApps cannot find the file python.exe mac linux curl token task scheduler cron -->

After **Add a computer or server › Backup client on it**, the box shows the token and three ways to install.
The setup installs **Python when it is missing**, puts the client in place, connects it, schedules it and starts
the first backup. Run it again at any time to update the client.

**Windows** — either:

- **Download the installer** onto that computer and double-click `ehs-backup-setup.bat`. If Windows says
  *Windows protected your PC*, press *More info › Run anyway*. This copy holds the token and deletes itself when
  done.
- **Or paste one line** into Command Prompt (the box shows it with the token filled in):

      curl.exe -fsSLo "%TEMP%\ehs-setup.bat" http://BOX/api/v1/vault/client/setup.bat && "%TEMP%\ehs-setup.bat" http://BOX TOKEN

It looks for Python 3.8 or newer; when there is none it installs Python 3.12 with `winget`, or downloads the
official installer from python.org (the computer needs the internet once for that). The client goes to
`%LOCALAPPDATA%\EasyHotSpot Backup`, and the task **EasyHotSpot Backup** in Task Scheduler runs it every 15
minutes.

**Mac and Linux** — in a terminal:

    curl -fsSL http://BOX/api/v1/vault/client/setup.sh | sh -s -- http://BOX TOKEN

It installs Python with the system's package tool when needed (it may ask for the computer's password), puts the
client in `~/.ehs-backup` and adds a cron line. On a Mac, give *cron* Full Disk Access (System Settings › Privacy
& Security) so it may read Documents and Desktop.

**By hand:** install Python, download `ehs-backup.py` from the box's dialog into a folder it can stay in, then
`python ehs-backup.py setup http://BOX TOKEN`, `python ehs-backup.py install`, `python ehs-backup.py run --force`.
On the computer, `python ehs-backup.py list` shows its snapshots and
`python ehs-backup.py restore --path FOLDER --to FOLDER` brings files back.

> **Tip:** *“The system cannot find the file …\WindowsApps\python.exe”* means Python is not really installed:
> that `python.exe` is only a shortcut to the Microsoft Store. Use the installer above. If you installed Python
> yourself, close the window and open a **new** Command Prompt, and type `py` instead of `python`.

> **Tip:** The token works like a password for that computer's backups. If it was seen by someone else, use
> the computer's menu › *How to install (makes a new token)*: the old token stops working.

## Snapshots and restoring {#vault-restore}
<!-- pages: /vault/restore/ · keys: restore snapshot browse file folder download tar original recover box settings database secret key hold delete version history disaster new box -->

[[Backup & recovery › Snapshots & restore]] lists every snapshot. **Open** one to browse it like a folder, find
a file by name, tick files or folders and:

- **Restore to a folder on the box** — nothing is replaced;
- **back where it came from** — type `RESTORE`; present files are replaced;
- **download** the ticked items as a `.tar` file.

**Recover this box** (on snapshots that hold the box's state): *Settings and history* works across versions;
*Everything* puts the exact database and the secret key back — for a fresh box of the same version.

**After a disaster, on a new box:** install EasyHotSpot, add the destination that holds the backups and tick
*There are EasyHotSpot backups there already*, type the password **or the recovery key**, then use
**Recover this box**. From a terminal: `ehs vault recover`.

## Partner boxes: colocation {#vault-partner}
<!-- pages: /vault/partner/ · keys: partner peer colocation second site branch offsite replicate box to box pairing code quota immutable ransomware lock -->

Two boxes can keep each other's backups.

1. On the box that will **keep** them: [[Backup & recovery › Partner boxes]] › **Keep backups for another box**.
   Choose the room it may use and how many days nothing can be deleted. Copy the **pairing code**.
2. On the box to **protect**: add a destination of kind *Partner EasyHotSpot box* and paste the code — best as a
   *second copy* of a local destination.

The partner receives only sealed packs, cannot read them, and refuses to delete or replace them during the
lock period — even when the other side's administrator password was stolen. Every request is signed; the secret
never travels. The boxes must reach each other: the same network, a VPN, or a forwarded port.

## Checks, drills and settings {#vault-settings}
<!-- pages: /vault/settings/ · keys: check verify scrub restore drill test alert late bandwidth limit upload nightly settings host -->

Every night the box gives room back, then reads part of every repository back (5 % by default) and verifies it.
Every Sunday it **really restores** a handful of files from the newest snapshot of every job and compares them.
A failed backup, a damaged repository, a failed drill or a job without a good backup for 36 hours raises an
alert through [[System › Monitoring & alerts]].

[[Backup & recovery › Backup settings]] holds these numbers, the upload limit for remote destinations, and the
switch that lets computers and partner boxes send backups here. From a terminal: `ehs vault status`.
