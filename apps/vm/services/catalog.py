"""Systems a machine can start from. Cloud images come from their makers' own addresses and are checked against the
makers' checksums; Windows and anything else come from an installation disc its owner uploads or gives the address of."""

SYSTEMS = [
    {"key": "debian13", "title": "Debian 13", "icon": "bi-hdd-rack", "text": "Small, calm, ready in a minute. A good first choice.",
     "file": "debian-13.qcow2", "url": "https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2",
     "sums": "https://cloud.debian.org/images/cloud/trixie/latest/SHA512SUMS", "size": "about 330 MB", "person": "admin", "rescue": True},
    {"key": "ubuntu2404", "title": "Ubuntu Server 24.04", "icon": "bi-ubuntu", "text": "What most guides on the internet are written for.",
     "file": "ubuntu-24.04.qcow2", "url": "https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img",
     "sums": "https://cloud-images.ubuntu.com/noble/current/SHA256SUMS", "size": "about 600 MB", "person": "admin", "rescue": True},
    {"key": "debian12", "title": "Debian 12", "icon": "bi-hdd-rack", "text": "The Debian before, for programs that ask for it.",
     "file": "debian-12.qcow2", "url": "https://cloud.debian.org/images/cloud/bookworm/latest/debian-12-genericcloud-amd64.qcow2",
     "sums": "https://cloud.debian.org/images/cloud/bookworm/latest/SHA512SUMS", "size": "about 330 MB", "person": "admin", "rescue": True},
    {"key": "alma9", "title": "AlmaLinux 9", "icon": "bi-hdd-stack", "text": "Like Red Hat Enterprise Linux, for business software.",
     "file": "almalinux-9.qcow2", "url": "https://repo.almalinux.org/almalinux/9/cloud/x86_64/images/AlmaLinux-9-GenericCloud-latest.x86_64.qcow2",
     "sums": "https://repo.almalinux.org/almalinux/9/cloud/x86_64/images/CHECKSUM", "size": "about 500 MB", "person": "admin", "rescue": False},
]
BY_KEY = {s["key"]: s for s in SYSTEMS}
VIRTIO = {"key": "virtio", "title": "Windows drivers (VirtIO)", "file": "virtio-win.iso",
          "url": "https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/stable-virtio/virtio-win.iso", "sums": "", "size": "about 700 MB"}
SIZES = [("small", "Small", 1024, 1, 10), ("medium", "Medium", 2048, 2, 20), ("large", "Large", 4096, 2, 40), ("xl", "Extra large", 8192, 4, 80)]
RECIPES = [("", "Nothing extra", "An empty server"), ("web", "Web server", "nginx, ready to serve pages"),
           ("docker", "Docker host", "Docker, apart from the box's own"), ("postgres", "Database", "PostgreSQL"),
           ("desktop", "Desktop", "A Linux desktop on its screen (2 GB or more)")]


def rescue_file():
    """The small Linux a rescue starts: the first one on the box that can do it."""
    from ..models import VmFile
    have = {f.key: f.file for f in VmFile.objects.filter(kind="cloud", status="ready")}
    return next((have[s["key"]] for s in SYSTEMS if s["rescue"] and s["key"] in have), "")
