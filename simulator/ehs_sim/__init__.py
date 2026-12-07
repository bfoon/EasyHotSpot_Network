"""
EasyHotSpot Lab — a crowd simulator for hotspot load and security testing.

Every simulated device is a real Linux network namespace with its own MAC address.  It asks the
hotspot for an address over DHCP, finds the captive portal the way a phone does, buys or types a
voucher, browses / streams / idles, and leaves.  Infected and attacker devices can be mixed in to
see what EasyHotSpot Shield catches and how fast.

Everything here is Python standard library only, so it runs on the appliance itself (built-in lab)
or on any Linux machine plugged into the hotspot side (external lab).
"""
__version__ = "1.0.0"

# Locally administered MAC prefix of every simulated device.  EasyHotSpot recognises it, labels
# their events "Lab drill", keeps them out of the security team's inbox and cleans them up.
LAB_OUI = "02:1a:b0"
