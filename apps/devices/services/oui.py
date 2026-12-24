"""Vendor lookup by MAC prefix. A compact built-in table of brands common in hotspot networks;
install.sh also drops the full IEEE list at /usr/share/easyhotspot/oui.txt when available."""
from pathlib import Path

BUILTIN = {
    "4c5e0c": "MikroTik", "6c3b6b": "MikroTik", "b869f4": "MikroTik", "cc2de0": "MikroTik", "d4ca6d": "MikroTik",
    "e48d8c": "MikroTik", "dc2c6e": "MikroTik", "2cc81b": "MikroTik", "48a98a": "MikroTik", "18fd74": "MikroTik",
    "08551d": "MikroTik", "c4ad34": "MikroTik", "744d28": "MikroTik", "64d154": "MikroTik", "000c42": "MikroTik",
    "002722": "Ubiquiti", "0418d6": "Ubiquiti", "24a43c": "Ubiquiti", "44d9e7": "Ubiquiti", "687251": "Ubiquiti",
    "788a20": "Ubiquiti", "802aa8": "Ubiquiti", "b4fbe4": "Ubiquiti", "dc9fdb": "Ubiquiti", "f09fc2": "Ubiquiti",
    "fcecda": "Ubiquiti", "e063da": "Ubiquiti", "74acb9": "Ubiquiti", "245a4c": "Ubiquiti", "18e829": "Ubiquiti",
    "14cc20": "TP-Link", "50c7bf": "TP-Link", "60e327": "TP-Link", "98dac4": "TP-Link", "c46e1f": "TP-Link",
    "e894f6": "TP-Link", "f4f26d": "TP-Link", "ac84c6": "TP-Link", "3460f9": "TP-Link", "1c3bf3": "TP-Link",
    # more TP-Link (and its Mercusys) prefixes seen on Archer / TL-WR routers — Devices › TP-Link fleet
    "001d0f": "TP-Link", "002127": "TP-Link", "0023cd": "TP-Link", "002586": "TP-Link", "002719": "TP-Link",
    "18a6f7": "TP-Link", "18d6c7": "TP-Link", "30b5c2": "TP-Link", "54c80f": "TP-Link", "54e6fc": "TP-Link",
    "5c899a": "TP-Link", "6466b3": "TP-Link", "647002": "TP-Link", "74da88": "TP-Link", "808917": "TP-Link",
    "8416f9": "TP-Link", "90f652": "TP-Link", "940c6d": "TP-Link", "a0f3c1": "TP-Link", "a42bb0": "TP-Link",
    "b04e26": "TP-Link", "b0487a": "TP-Link", "b0be76": "TP-Link", "bc4699": "TP-Link", "c025e9": "TP-Link",
    "c04a00": "TP-Link", "c4e984": "TP-Link", "cc3429": "TP-Link", "cc32e5": "TP-Link", "d80d17": "TP-Link",
    "d85d4c": "TP-Link", "e005c5": "TP-Link", "e4c32a": "TP-Link", "ec086b": "TP-Link", "ec172f": "TP-Link",
    "ec888f": "TP-Link", "f0a731": "TP-Link", "f4ec38": "TP-Link", "f81a67": "TP-Link", "f8d111": "TP-Link",
    "005f67": "TP-Link", "3c846a": "TP-Link", "503eaa": "TP-Link", "6032b1": "TP-Link", "788cb5": "TP-Link",
    "98254a": "TP-Link", "9c5322": "TP-Link", "a84b4d": "TP-Link", "b0a7b9": "TP-Link", "c006c3": "TP-Link",
    "d46e0e": "TP-Link", "dc0077": "TP-Link", "e848b8": "TP-Link", "f4848d": "TP-Link", "30de4b": "TP-Link",
    "b0958e": "TP-Link", "cc08fb": "TP-Link", "94d9b3": "TP-Link",
    "001882": "Huawei", "00e0fc": "Huawei", "48ad08": "Huawei", "e0247f": "Huawei", "70723c": "Huawei",
    "00259e": "Huawei", "80b686": "Huawei", "c8d15e": "Huawei", "0c37dc": "Huawei", "f4c714": "Huawei",
    "000c29": "VMware", "005056": "VMware", "080027": "VirtualBox", "525400": "QEMU/KVM",
    "001b21": "Intel", "3c970e": "Intel", "a0369f": "Intel", "f8bc12": "Dell", "b8ca3a": "Dell",
    "00000c": "Cisco", "001bd4": "Cisco", "58ac78": "Cisco", "00226b": "Cisco-Linksys", "c0c1c0": "Cisco-Linksys",
    "001e58": "D-Link", "1cbdb9": "D-Link", "c8be19": "D-Link", "7062b8": "D-Link",
    "001132": "Synology", "00113d": "Hikvision", "4419b6": "Hikvision", "bcad28": "Hikvision", "c056e3": "Hikvision",
    "3ce36b": "Dahua", "90021f": "Dahua", "e0508b": "Dahua", "9c8e99": "Hewlett Packard", "3c4a92": "HP",
    "b827eb": "Raspberry Pi", "dca632": "Raspberry Pi", "e45f01": "Raspberry Pi", "2ccf67": "Raspberry Pi",
    "a4c138": "Tenda", "c83a35": "Tenda", "cc2d21": "Tenda", "ec8ac7": "Fiberhome", "e8b541": "ZTE", "0019c6": "ZTE",
    "f80bcb": "Cambium", "000456": "Cambium", "58c17a": "Cambium", "bc3e07": "Grandstream", "000b82": "Grandstream",
    "94a1a2": "Ruijie", "586163": "Ruijie", "001fc6": "Netgear", "a040a0": "Netgear", "28c68e": "Netgear",
    "f0b4d2": "D-Link", "286c07": "Xiaomi", "64cc2e": "Xiaomi", "a8bb50": "Xiaomi",
    "ac3743": "Apple", "f0dbe2": "Apple", "a4b197": "Apple", "3c0754": "Apple", "e0b9ba": "Apple",
    "5c0a5b": "Samsung", "8c7712": "Samsung", "d0176a": "Samsung", "fcc734": "Samsung", "a0cbfd": "Samsung",
    "0024e4": "Withings", "001e10": "Huawei", "70f11c": "Tecno", "d8ce3a": "Infinix", "3c2af4": "Brother",
}
_full = None


def vendor(mac):
    global _full
    if not mac:
        return ""
    p = mac.lower().replace(":", "").replace("-", "")[:6]
    if p in BUILTIN:
        return BUILTIN[p]
    if _full is None:
        _full = {}
        f = Path("/usr/share/easyhotspot/oui.txt")
        if f.exists():
            for line in f.read_text(errors="ignore").splitlines():
                if "(base 16)" in line:
                    k, _, v = line.partition("(base 16)")
                    _full[k.strip().lower()] = v.strip()
    if int(p[1], 16) & 2:
        return "Private (randomised MAC)"
    return _full.get(p, "")


def guess_kind(vendor_name):
    v = (vendor_name or "").lower()
    if any(x in v for x in ("mikrotik", "cisco", "juniper")):
        return "router"
    if any(x in v for x in ("ubiquiti", "cambium", "tp-link", "tenda", "ruijie", "grandstream")):
        return "ap"
    if any(x in v for x in ("hikvision", "dahua")):
        return "camera"
    if any(x in v for x in ("apple", "samsung", "xiaomi", "tecno", "infinix", "randomised")):
        return "client"
    if any(x in v for x in ("brother", "hewlett", "hp")):
        return "printer"
    return "other"
