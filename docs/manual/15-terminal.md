---
title: The terminal (ehs)
icon: bi-terminal
summary: Every ehs command, for SSH or the box's own screen — handy when the web page can't be reached.
pages: /system/console/
---

Sign in over SSH (or unlock the box's screen and choose **11 Shell**) and type `ehs` followed by a command. `ehs` alone
shows the status. Everything here can also be done in the browser.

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
