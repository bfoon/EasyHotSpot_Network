# EasyHotSpot Rescue

A USB stick for boxes the normal updates and box tools can't fix: the box doesn't start properly, an update is
stuck, nobody can sign in, DHCP/DNS fails, the firewall locked everyone out, the disk is full or failing.

## Get it

* **GitHub:** Actions → **EasyHotSpot Rescue ISO** → *Run workflow*. About 15–25 minutes later it is under
  **Releases** (`rescue-<version>-<commit>`), with its SHA-256. Pushing a tag `rescue-…` does the same.
* **A Debian 13 PC:** `sudo apt-get install -y live-build xorriso && sudo bash packaging/rescue/build-rescue-iso.sh`
  → `dist/`.

Write it to a stick like the installer ISO (balenaEtcher, Rufus in **DD mode**, or `dd`).

## Use it

Boot the box from the stick. The boot menu offers:

| entry | for |
|---|---|
| EasyHotSpot Rescue | the usual |
| … run from memory | the stick can come out after start: rescue several boxes with one stick |
| … safe graphics | a screen that stays black |
| Memory test | a box that freezes or crashes at random |

The menu opens by itself and finds the box's disk. **Nothing is changed until you choose it.**

1. **Doctor**: checks disk space, the code and its Python environment, settings and secrets, script permissions,
   a stuck or failed update, services switched off or masked, the DHCP/DNS configuration (tested by the box's own
   dnsmasq), what failed at the last start (read from the box's journal), kernel freezes and memory errors, and disk
   health (SMART). Each problem it finds comes with a fix, already selected.
2. **Repairs now**, made on the disk: make scripts runnable, free disk space (the newest update snapshot is kept, so
   rollback still works), stop a stuck update, fix DHCP/DNS, switch services back on, **put the EasyHotSpot code back**
   from the stick (data, settings and the Python environment are kept).
3. **Missions**: the stick can't run the box's database or network, so it leaves jobs that the **box carries out
   itself at its next start**, with everything running, shown on its screen and logged to
   `/var/log/easyhotspot/rescue-missions.log`:
   * new web admin password (shown on the rescue screen and as a QR code)
   * **technician port**: `192.168.250.1` on a cable port, firewall opened for `192.168.250.0/24`. Give your laptop
     192.168.250.2 and open http://192.168.250.1/
   * locked out: empty the firewall once (Apply puts it back)
   * fix and start DHCP/DNS · write the network configuration again · roll back the last update
   * unlock the box's screen · health report once it runs
4. **Save the box** to a USB drive: settings, secrets, database files and the newest database snapshot. Do this
   before anything drastic.
5. **Rescue report** for support: `.tar.gz` with no passwords or keys, plus a QR code of the doctor's findings.
6. **Repair a disk** (fsck / xfs_repair) · **remote help**: SSH on with a fresh password, shown with a QR code ·
   shells inside the box (`chroot`) and on the stick (`smartctl`, `testdisk`, `ddrescue`, `nft`, `tcpdump`…).

Then **Restart** and take the stick out.

## Files

* `build-rescue-iso.sh`: live-build configuration, packages, firmware, boot menu (`menu.py`).
* `chroot/ehs-rescue`: the menu. `chroot/rescue-lib.sh`: the work behind it (tested by `tests/test_rescue.py`
  on a fake box disk).
* `chroot/ehs-rescue-missions` + `.service`: the box's side, copied onto the box's disk when a mission is left.
* `missions/*.sh`: the missions.
