"""Devices › TP-Link fleet: find the TP-Link routers behind the MikroTiks (and on the box's own network), take an
inventory, and manage them from the box — the way Tether does on the local Wi-Fi.

    scan.py     who is a TP-Link: the MikroTiks' ARP, DHCP and hotspot lists + the box's own, by MAC maker and
                DHCP name, then each one's own page (what kind of TP-Link it is)
    relay.py    reaching one the box can't reach straight: a forward on the MikroTik in front of it
    luci.py     the box's own login to the routers' web API (Archer C/AX/BE firmware with /cgi-bin/luci)
    lib.py      the same through the open-source tplinkrouterc6u library, when the owner switches it on
    fleet.py    what the pages, the terminal and the schedule do: refresh, reboot, Wi-Fi on/off, clients, health
    cli.py      `ehs tplink …`
"""
