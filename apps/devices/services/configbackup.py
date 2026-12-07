import hashlib
import io
import logging

from ..models import ConfigBackup

log = logging.getLogger("ehs.devbackup")
COMMANDS = {
    "mikrotik": "/export show-sensitive",
    "openwrt": "uci export",
    "ubiquiti": "cat /tmp/system.cfg 2>/dev/null || mca-ctrl -t dump-cfg",
    "cisco": "terminal length 0\nshow running-config",
    "linux": "tar -czf - /etc 2>/dev/null | base64",
}


def fetch(device, timeout=20):
    import paramiko
    cmd = COMMANDS[device.backup_kind]
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(device.ip, port=device.ssh_port, username=device.ssh_user, password=device.get_ssh_password(),
                timeout=timeout, allow_agent=False, look_for_keys=False)
    try:
        if device.backup_kind == "cisco":
            chan = cli.invoke_shell()
            chan.send(cmd + "\n")
            import time
            time.sleep(4)
            out = io.StringIO()
            while chan.recv_ready():
                out.write(chan.recv(65535).decode(errors="ignore"))
            return out.getvalue()
        _, stdout, stderr = cli.exec_command(cmd, timeout=timeout)
        return stdout.read().decode(errors="ignore") or stderr.read().decode(errors="ignore")
    finally:
        cli.close()


def _normalise(text):
    # RouterOS exports start with a timestamp comment that changes every run
    return "\n".join(l for l in text.splitlines() if not l.startswith("# ") or "by RouterOS" in l)


def backup_device(device):
    if device.backup_kind == "none" or not device.ip or not device.ssh_user:
        return None
    try:
        text = fetch(device)
    except Exception as exc:
        log.warning("config backup %s failed: %s", device, exc)
        return ConfigBackup.objects.create(device=device, content="", sha256="", changed=False, error=str(exc)[:300])
    digest = hashlib.sha256(_normalise(text).encode()).hexdigest()
    last = device.config_backups.exclude(sha256="").first()
    return ConfigBackup.objects.create(device=device, content=text, sha256=digest,
                                       changed=not last or last.sha256 != digest)
