---
title: Looking after the box
icon: bi-gear
summary: Users and roles, modules, backups, updates, the box's own screen and lock, logs and restarting.
pages: /system/ /backup/
---

The System area keeps the box healthy: who may do what, which features are on, backups, updates, and the box's own
screen.

## Users and roles {#users-roles}
<!-- pages: /system/users/ · keys: users roles accounts staff operator reseller viewer read only admin superadmin create disable password -->

In [[System › Users & roles]] **Create** an account for each person and give them a role:

| Role | Can |
|---|---|
| Super admin | everything, including users |
| Administrator | everything except making super admins |
| Operator | vouchers, sessions, selling, sales and resellers — for shop staff |
| Reseller / agent | only their own reseller page: wallet, buy and print |
| Read-only | look at everything, change nothing |

**Set** gives a new password; **Disable** stops an account without deleting its history. Each person changes their own
password and makes an API token in [[user menu › Password & API token|/account/]].

## Turn features on or off (modules) {#modules}
<!-- pages: /system/modules/ · keys: modules features turn on off hide menu printing mikrotik ai lab taptap phone app traffic analytics -->

[[System › Modules]] switches whole areas on or off — hotspot, money, print server, phone app, MikroTik controller,
devices, monitoring, Shield, AI, TapTap, the lab, backups. Off, a module's menus, pages and background jobs go away;
your data stays. Modules that run a service start or stop at the next Apply. Terminal: `ehs module list`,
`ehs module on printing`.

## Box settings {#settings}
<!-- pages: /system/settings/ · keys: settings business name hostname currency logo phone email safe apply seconds report email telegram -->

[[System › Settings]]: the box's name on the network, your **business name**, phone, email and **logo** (on the login
page and vouchers), the **currency**, how many seconds **safe apply** waits for your confirmation, and where the daily
report goes (email, Telegram).

## Backups and restoring {#backups}
<!-- pages: /backup/ · keys: backup restore passphrase sftp download upload move to new box disaster recovery daily keep -->

One encrypted file holds everything — settings, vouchers with their remaining time, sales and history.

- The box backs up **every night** and keeps the newest copies (14 by default). **Back up** makes one now.
- In **Settings**: a **passphrase** that encrypts the files (keep it safe — without it a backup can't be read), whether
  to include history, and an optional copy to an **SFTP server**.
- **Restore** puts a backup back; **Upload** brings in a file from elsewhere — for example to move to a new box or a VM.

Terminal: `ehs backup create`, `ehs backup list`, `ehs backup restore FILE`. Console menu option **9** makes a backup.

## Updates: how the box keeps itself current {#updates}
<!-- pages: /system/updates/ · keys: update upgrade new version install now rollback maintenance window automatic urgent security github download slow line incompleteread -->

The box checks for a new version every few hours, downloads it, and installs it at the **maintenance time** (04:00 by
default). It downloads **only the files that changed** — usually a few hundred KB — each checked against GitHub's
hash; on a slow line that keeps dropping, only the file it was on is fetched again, and what arrived is kept. Each install takes a snapshot first, runs the database changes, restarts the services (customers stay
online), and tests itself — and **rolls back by itself** if anything fails. Urgent and security fixes download at once
and ask you to restart.

[[System › Updates]]: **Check now**, **Download**, **Install & restart now**, **Roll back last update**, **Pause**,
**Skip this version**, the update mode (automatic, download only, notify only or off), the maintenance time and the
log of every run. After an update, read [What's new](help:whats-new) — the manual itself updates with the box.

Terminal: `ehs update status`, `ehs update now`, `ehs update rollback`, `ehs update log`. Console menu option **18**.

## Updating by hand (git) {#update-by-hand}
<!-- keys: git pull git am patch manual update refresh migrate finish update -->

Pull or apply patches in the box's folder, and the box's git hooks finish the job. If you copied files by hand, finish
with:

```
ehs update refresh
```

It installs new packages, runs the database changes, restarts the services and self-tests — the same steps as an
automatic update, without the snapshot.

## The box's own screen and lock (Console Guard) {#console-guard}
<!-- pages: /system/console/ · keys: console screen keyboard pin recovery key lock unlock lockdown usb shell idle boot menu -->

The screen and keyboard plugged into the box start **locked**. Open them with the **console PIN**, the **recovery key**
or an admin's login. Wrong tries wait longer each time; the console locks itself after a few idle minutes.

In [[System › Box console & lock]]: **Save PIN**, make a **New recovery key** (and **Print** it — store it somewhere
safe), **Lock the console now**, and **Lock down** the hardware: the boot menu is protected by the recovery key,
Ctrl+Alt+Del and SysRq are off, and there are no other login prompts. Every unlock, wrong PIN, shell and USB device goes
to the Shield log and your alerts. Terminal: `ehs console status|pin|recovery-key|lock|lockdown`.

## The console menu {#console-menu}
<!-- keys: console menu box screen options pfsense recovery 1 2 3 18 19 -->

On the box's screen (after unlocking) or with `ehs menu`:

| # | Option |
|---|---|
| 1 | Status overview |
| 2 | Quick setup (assign ports, networks) |
| 3 | Apply configuration now |
| 4 | Roll back last configuration |
| 5 | Reset admin password |
| 6 | Live sessions (top) |
| 7 | Ping / traceroute |
| 8 | Show network topology |
| 9 | Create backup |
| 10 | Allow web UI from WAN (remote rescue) on/off |
| 11 | Shell |
| 12 | Reboot |
| 13 | Power off |
| 14 | Check internet connection |
| 15 | RouterOS terminal (MikroTik commands) |
| 16 | Security status (Shield) |
| 17 | Ask the AI |
| 18 | Update EasyHotSpot |
| 19 | Help: search the manual |

## Restart or switch off {#reboot}
<!-- keys: reboot restart power off shut down -->

User menu › **Reboot** restarts the box; customers are logged back in when it comes up. On the box's screen: console
menu options **12** (reboot) and **13** (power off).

## Logs: audit, errors and apply history {#logs}
<!-- pages: /system/audit/ /system/errors/ /system/applies/ · keys: audit log who changed error log reference traceback bug report apply history -->

- [[System › Audit log]] — every change by every admin (and the AI), with what changed.
- [[System › Error log]] — when a page shows an error **reference**, it is here with the full details; send it to
  whoever supports you. Repeats are folded, errors from older code are marked and can be cleared. Terminal:
  `ehs errors`, `ehs errors REF`, `ehs errors clear older`.
- [[System › Apply history]] — every apply and rollback.
