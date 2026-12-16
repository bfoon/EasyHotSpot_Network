# EasyHotSpot installer ISO

Debian 13 netinst + the EasyHotSpot code + unattended answers → a USB stick that turns any PC into a dedicated
EasyHotSpot box.

## Get it

* **GitHub:** Actions → **EasyHotSpot ISO** → *Run workflow*. About 5 minutes later the ISO is under **Releases**
  (`iso-<version>-<commit>`), with its SHA-256.
* **Any Debian/Ubuntu PC:** `sudo apt-get install -y xorriso && bash packaging/iso/build-iso.sh` → `dist/`.

## Use it

1. Write it to a USB stick: balenaEtcher, Rufus (**DD mode**), or `sudo dd if=EasyHotSpot-….iso of=/dev/sdX bs=4M status=progress oflag=sync`.
2. Plug the box's **first cable port** into a network with internet (DHCP), boot from the stick.
3. Pick **Install EasyHotSpot – erase the whole first disk** (no questions) or **– I choose the disk**.
   Nothing starts by itself: you choose.
4. It installs Debian (no desktop), restarts, and at the first start installs EasyHotSpot. The screen shows the
   progress (10–30 minutes), then only the EasyHotSpot console with the web UI address.

| login | user | password |
|---|---|---|
| web UI (`http://<box>/`) | `admin` | `easyhotspot` — change it |
| Linux (SSH, console shell) | `ehsadmin` | `easyhotspot` — change it: `passwd` |

The first cable port that has internet becomes the WAN; the other ports become the hotspot when nothing answers
DHCP on them (an existing office network is left alone). Change it all later in the Setup wizard.

## Files

* `build-iso.sh` — downloads the newest Debian 13 netinst (checked against Debian's SHA512SUMS), adds `/ehs` and the
  two boot entries (BIOS and UEFI), writes the ISO with the original boot records.
* `preseed.cfg` — the unattended answers (`preseed-disk.cfg` is made from it, without the disk answers). The disk it
  erases is the first one that is not the USB stick itself.
* `ehs-iso-firstboot.sh` / `.service` — first start: waits for the internet, `install.sh --image`, then the
  appliance first boot (`packaging/ova/ehs-appliance-firstboot.sh`).
