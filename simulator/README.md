# EasyHotSpot Lab — crowd & attack simulator

Every simulated device is a real Linux network namespace with its own MAC address (`02:1a:b0:…`).
It gets an address over DHCP, detects the captive portal like a phone, types or buys a voucher,
then browses, streams, games or idles. Infected phones and attackers can be mixed in; the lab
keeps a Shield scorecard (what was detected, how fast, what was stopped) and writes a graded report.

## Two ways to run it

**Built-in** — on the EasyHotSpot box itself: *Lab* in the web UI, or `ehs lab run smoke-test`.
Devices plug into the hotspot bridge; a fake internet (198.18.0.0/15) answers their traffic, so no
real bandwidth is used. Good for features, Shield drills and crowds of a few hundred.

**External** — from another Linux machine (or Windows, below) (Python 3.11+, root) cabled to the hotspot side, so the
box is measured without the simulator eating its CPU:

    sudo ./ehs-sim doctor --iface eth1
    sudo ./ehs-sim run market-day --iface eth1 --api http://192.168.1.10 --token <lab token>

The dashboard is at `http://<that machine>:8090/`. The lab token is on the box's Lab page; it only
opens `/api/v1/lab/`. Without a token use `--codes vouchers.txt` (one code per line).
On a VM, set the hotspot-side NIC's promiscuous mode to *Allow all* (macvlan needs many MACs).
Wi-Fi cards cannot carry many MACs — use Ethernet. `--internet real` (default for external runs)
downloads from the real internet; `--internet http://sink` uses `ehs-sim sink` on a WAN-side machine.

## On Windows

The same simulator runs natively on Windows 10/11. Windows cannot create hundreds of network cards,
so on Windows every simulated device is a small virtual network card inside the program — with its
own MAC address, ARP, DHCP, IP, TCP and TLS — sending real Ethernet frames through **Npcap**.
To the hotspot each one is just another phone.

1. Install **Python 3.11+** from python.org (tick *Add python.exe to PATH*).
2. Install **Npcap** from https://npcap.com (keep *WinPcap API-compatible mode* ticked).
3. Cable the PC's **Ethernet** port to the hotspot side (an access point's switch port). Wi-Fi
   adapters cannot carry the extra MAC addresses.
4. Unzip, double-click **EasyHotSpot Lab.bat**, pick the adapter, optionally enter your box's
   address and lab token. The dashboard opens at http://127.0.0.1:8090/.

From a command prompt: `ehs-sim interfaces`, `ehs-sim doctor --iface 3`,
`ehs-sim run red-team --iface 3 --api http://192.168.1.10 --token <lab token>`.
If Npcap was installed "restricted to administrators", run the .bat as administrator.
Good for a few hundred devices and a few hundred Mb/s from one PC; for bigger crowds use Linux.
On Linux you can try the same stack with `--backend pcap` (needs libpcap).

## Scenarios

`ehs-sim scenarios` lists them: smoke-test, cafe, market-day, payday, evening-streaming,
stadium-rush, red-team, outbreak, city-scale. They are TOML files in `ehs_sim/scenarios/` —
copy one to make your own (`ehs-sim run my.toml`).

## Personas

Customers: browser, social, streamer, downloader, gamer, idler, buyer, trial, typo, roamer, sharer.
Infected: infected (beacons, DGA, DNS tunnelling, Telnet/SMB spreading, spam, mining, droppers, torrent).
Attackers: voucher-guesser, gateway-scanner, web-attacker, ssh-bruteforcer, dhcp-starver,
rogue-dhcp, spoofer (session hijack), flooder.

All attack drills target only the box and the lab's fake internet range (198.18.0.0/15, never routed
on the internet). There is no exploit code and no real malware. Use it only on networks you run.

After a run, *Clean up lab data* (or the automatic clean-up of built-in runs) removes lab vouchers,
sessions, sandbox purchases, drill alerts, blocks and DHCP leases. `ehs-sim cleanup` removes any
namespaces a crashed run left behind.
