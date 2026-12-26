---
title: Virtual machines
icon: bi-pc-display
summary: Whole computers inside the box — Linux in a few clicks, Windows from your disc — with moments to go back to, backups that are proved, a rescue, and networks of their own.
pages: /vm/
---

A virtual machine is a computer that runs inside the box: with its own system, disk, memory and address. Use one for
the accounts program that needs Windows, a server you want apart from the box, or to try something without risk.

## Can this box do it, and switching it on {#vm-start}
<!-- pages: /vm/ /vm/settings/ · keys: virtual machine vm hypervisor kvm qemu vt-x svm amd-v bios virtualization install module nested requirements -->

Switch on **Virtual machines** in [[System › Modules]]. The box looks first, and refuses with the reason when it can't:

- **Processor**: a 64-bit Intel or AMD with virtualization (Intel VT-x or AMD-V) switched on in the BIOS / UEFI setup.
  A box that is itself a virtual machine needs *nested virtualization* from the machine it runs on.
- **Memory**: 4 GB or more; 8 GB is comfortable. **Two processor cores**, and **15 GB of free disk**.

Then open [[Virtual machines › Machines]] and press **Install** (about 160 MB, a few minutes). The hotspot keeps running.

An eighth of the memory (at least 1 GB, at most 4 GB) always stays the box's: a machine that would take it does not
start, and says so. Shut your machines down before you switch the module off again. When the box is busy, customers go first; see **Virtual machines** in [[System › Resources]].

## Make a machine {#vm-new}
<!-- pages: /vm/new/ /vm/media/ · keys: new machine linux debian ubuntu almalinux windows 11 iso disc virtio drivers import vmdk vdi vhdx copy clone size password ssh key recipe -->

**New machine** on [[Virtual machines › Machines]]:

- **Debian, Ubuntu, AlmaLinux**: choose it, a user name and a password. The box downloads the system once, checks it against
  its maker's checksums, and the machine sets itself up. It can become a web server, Docker host, database or desktop
  by itself. An SSH key and a script for its first start are under the small arrow.
- **Windows**: put your own installation disc (.iso) on the box under [[Virtual machines › Systems & discs]], by upload or
  web address, and get the **Windows drivers** disc there too. New Windows machines have Secure Boot and a TPM 2.0 chip,
  which Windows 11 asks for. Open the screen right after you made the machine and press a key when it asks to start from
  the disc; too late, press **Reset button**. After you installed the drivers from the second drive, switch on **Fast disks and network**
  on the machine's page.
- **Another disc**: any system that comes as an .iso file.
- **A disk image**: a machine from VMware, VirtualBox, Hyper-V or Proxmox (.vmdk, .vdi, .vhdx, .qcow2, .img).
- **A copy** of a machine that is off.

An upload goes on where it was when the connection breaks. Keep its page open.

## Its screen, and switching it on and off {#vm-screen}
<!-- pages: /vm/ · keys: screen console vnc keyboard ctrl alt del paste text full screen shut down power reset frozen pause plug -->

**Open its screen** shows the machine in your browser, with mouse and keyboard; it also works on a phone. **Type a text**
types something for you, a long password for example. The screen comes back by itself after a restart.

**Shut down** presses its power button and waits until it is off. When it does not react, **It does not react** has
pause, the reset button, and the plug. The box shuts machines down properly before it goes off itself, and starts
them again afterwards (**Start it when the box starts**).

The box watches them every minute. A machine that crashes is started again. One that is frozen, and whose guest agent has
been silent for 5 minutes, is reset. One that crashes again and again is left off, and you are told.

## Go back: moments, backups, rescue {#vm-back}
<!-- pages: /vm/backups/ · keys: snapshot restore backup recover rollback undo rescue password fsck repair boot grub bin deleted test drill recovery -->

**Moments** (on the machine's page, *Go back in time*): **Keep this moment** before you change something. Going back takes
seconds, and what was open is open again. The box keeps the moment you leave first, so you can also undo going back.
Moments are on the same disk as the machine: they are not a backup.

**Backups** are full copies, made while the machine runs. New machines are backed up every week; change that in **The plan**.
Every night the box starts one new backup, without a network, and notes on [[Virtual machines › Backups & bin]] whether it
works: its agent answered, or a picture of its screen for you to judge. **Restore** puts a backup over the machine, and
**As a new machine** makes a second one of it. To have the backups somewhere else too, choose a folder on another disk in
[[Virtual machines › Machine settings]], or add the folder to a job in [[Backup & recovery › Backup jobs]].

**Rescue** is for a Linux machine that does not start. A small Linux starts in the machine and works on its disks:

- **Check and repair its disks**,
- **Set a new password** for someone, without the old one,
- **Repair how it starts**: new start files and start menu, after a failed update,
- **Open its files**: sign in on its screen and look in `/mnt/broken`.

It uses the box's Debian, so get that one first under [[Virtual machines › Systems & discs]]. For Windows, start from its
installation disc and use the repair there.

**The bin** keeps a deleted machine, or the one a restore replaced, for 7 days.

## Their networks {#vm-networks}
<!-- pages: /vm/networks/ · keys: network bridge nat isolated office port forward internet address dns name dhcp firewall hotspot customers -->

[[Virtual machines › Their networks]] shows who reaches whom. A network is one of three kinds:

- **Open to the office**: the office opens its machines, by address or by name (`shop-server.vm.lan`). They reach the internet.
- **Internet only**: they reach the internet, and nobody reaches them.
- **Closed off**: they see only each other.

A machine's address stays the same. The office's devices are out of reach for machines until you allow it on the network.
Hotspot customers never reach a machine, and machines never reach the box's own pages. If one of the box's networks is on a
bridge, a machine can also be plugged straight into it.

**Open to the internet** on a machine's page gives it a port on the internet side, for everybody or for one address. Use
another number than the box itself: `2222` on the internet for `22` in the machine.

These changes are applied at once, unless other changes of yours are waiting. Then press **Apply** yourself.
