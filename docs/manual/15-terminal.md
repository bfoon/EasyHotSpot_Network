---
title: The terminal (ehs)
icon: bi-terminal
summary: Every ehs command — in the browser (System › Terminal), over SSH or on the box's own screen.
pages: /system/console/ /system/terminal/
---

Open [[System › Terminal]] in the browser, sign in over SSH, or unlock the box's screen. Then type `ehs` followed by a
command. `ehs` alone shows the status, and `ehs shell` gives an `ehs›` prompt where you can leave out `ehs`.

## The terminal in your browser {#web-terminal}
<!-- pages: /system/terminal/ · keys: terminal web terminal browser console command line cli ehs shell prompt tab completion history ssh without ssh -->

[[System › Terminal]] is a real terminal on the box, in the browser. Only admins can open it, and it runs as you.

- **Type commands without `ehs`.** Press **Tab** to complete commands, sub-commands and options. **↑** and **↓**
  go through what you typed before, and **Ctrl+R** searches it. **Ctrl+C** stops a running command (like `top`).
- **Click instead of typing.** The shortcuts on the left run common commands (overview, its address, who hands out
  addresses, vouchers, RADIUS logins…). The ones marked **…** wait for you to finish the line. Search **Find a
  command** for anything else; click a command's name to see its help.
- **Several terminals.** Press **+** for another tab. Terminals keep running while you reload the page or visit
  others, and they come back with everything they printed. One closes after 20 idle minutes, or 3 minutes after
  nobody has it open.
- **Copy, download, zoom.** The toolbar copies the selection (or everything), downloads what the terminal printed,
  and changes the text size.
- **Everything is logged.** Each command goes to [[System › Audit log]] under your name.

A few things stay on their own pages, because they could cut the browser off or open a raw shell. These are the
console menu, the box's screen lock (Console Guard), and changing the box's address:
[[Network › Box address & DHCP/DNS]] follows the box to its new address. `apply` always runs in safe mode here.

## Linux tools and the root shell {#terminal-linux}
<!-- pages: /system/terminal/ · keys: linux tools root shell sudo su bash ping traceroute mtr dig curl ip ss tcpdump journalctl dmesg top df du systemctl nft subscription recorded sessions -->

What the terminal can do beyond `ehs` comes with the box's TapTap subscription — the card at the top of
[[System › Terminal]] says which this box has:

- **ehs commands** — always.
- **Linux tools** — `ping`, `traceroute`, `mtr`, `dig`, `curl`, `ss`, `tcpdump`, `journalctl`, `dmesg`, `df`, `du`,
  `free`, `ethtool`, `iw`, `nft`, `conntrack`, `systemctl`, `wg` and more, run as root. Type them by name
  (`ss -tulpn`, `journalctl -p err -n 100`); `ip`, `top` and a few others share a name with an `ehs` command, so
  write `linux ip -br addr`. `linux` lists them all. They look but never change anything: `ip` shows and never sets,
  `tcpdump` prints at most 500 packets and never writes a file, `systemctl` shows the status but starts nothing.
- **Root shell** — type `root` (or `sudo -i`), then your password again: a full root shell in the browser. It closes
  after 15 idle minutes. **Every session is recorded** on the box and listed on this page under *Root shell
  sessions*. On the box's own screen, the console's **Shell** opens the same recorded root shell. Over SSH:
  `ehs root`.

Subscribe from [[System › Modules]] › *More from TapTap* ([Paid modules and subscriptions](help:modules-subscriptions)).

## Everyday commands {#cli-everyday}
<!-- keys: ehs status top apply confirm rollback setup menu report terminal commands cli ssh -->

```
ehs status                 WANs, networks, people online, sales today
ehs top                    live users, sorted by bandwidth
ehs apply                  put saved settings on the wire (safe mode)
ehs confirm | rollback     keep or undo the last apply
ehs setup                  quick setup: ports and networks
ehs menu                   the console menu
ehs report [--day DATE]    sales and usage summary
ehs passwd [USER]          reset a password (locked out)
```

## The box's address, DHCP and DNS commands {#cli-address}
<!-- keys: ehs ip fixed static ip address dhcp serve dhcp server dns forwarder scan who hands out addresses cli -->

```
ehs ip                      the box's address on each internet port (and whether it comes from DHCP)
ehs ip fixed [PORT] [ADDR]  give it a fixed address — asks what's missing, offers free ones, then checks
                            the gateway, the internet, DNS and the MikroTiks and asks you to keep it
ehs ip dhcp [PORT]          back to an address from DHCP
ehs ip free [PORT]          addresses nothing answers on (good fixed ones)
ehs ip check PORT ADDR      is this address free?
ehs serve                   is the box the DHCP server / DNS forwarder on its network?
ehs serve scan [PORT]       which DHCP servers answer there (your router, a rogue one…)
ehs serve dhcp on [PORT] [--range A-B] [--lease 12h] [--gateway IP] [--dns box|router|IP,IP] [--apply]
ehs serve dhcp off [PORT]   ·   ehs serve dns on|off [PORT]
```

On the box's screen, menu options **20** and **21** do the same step by step.

## Hotspot commands {#cli-hotspot}
<!-- keys: ehs plan voucher session gen list show disable kick cli vouchers -->

```
ehs plan list | add NAME PRICE MINUTES [--type uptime|validity|data] [--down KBPS] [--devices N]
ehs voucher gen "Day Pass" 100 [--pdf /tmp/day.pdf] | list | show CODE | disable CODE
ehs session list | kick IP
```

## Network and firewall commands {#cli-network}
<!-- keys: ehs wan net fw diag device topology cli network firewall block forward ping -->

```
ehs wan list | add NAME IFACE [--proto dhcp|static|pppoe|lte] [--weight N] [--mode balance|failover] | del | weight
ehs net list | add NAME IFACE CIDR [--zone hotspot] | del | check
ehs fw list | block 1.2.3.4 | unblock 1.2.3.4 | forward 8080 10.10.0.5 80
ehs diag ping|traceroute|mtr|dns|arping TARGET [--iface eth1]
ehs device list | scan [CIDR] | ping NAME
ehs topology               your network as a tree, with live status
```

## Security, AI, updates and the rest {#cli-more}
<!-- keys: ehs security ai update backup module print lab ros console taptap errors help cli -->

```
ehs security status|events|tail|incidents|block|unblock|blocked|posture|fix|rules|ids|ips
ehs ai ask "…" | missions | run NAME | approvals | approve ID | reject ID | test
ehs update status|check|now|download|install|refresh|rollback|history|log|mode MODE|radius SECS
ehs backup create | list | restore FILE
ehs module list | on KEY | off KEY
ehs print status | printers | jobs | users | release JOB | cancel JOB
ehs lab status | scenarios | run SCENARIO | stop | watch | cleanup
ehs ros ["/ip hotspot active print"]
ehs console status | pin | recovery-key | lock | lockdown | unlockdown
ehs taptap login | status | poll | tunnel | disconnect | id
ehs errors [REF] | clear REF|older|all
```

## Search this manual from the terminal {#cli-help}
<!-- keys: ehs help manual search terminal pdf -->

```
ehs help                         the chapters
ehs help vouchers                the best tips for a question, with their text
ehs help "add a second internet"
ehs help --pdf /tmp/manual.pdf   the whole manual as a PDF
```
