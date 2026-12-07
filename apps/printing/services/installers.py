"""
One-click printer installers for Windows, macOS, Linux, iPhone/iPad and Android.

Every installer:
  1. asks (or is told, for silent mass deployment) the office, department / unit, the person and whether
     prints from this computer are billed,
  2. registers the computer with the box (so every job is attributed to computer → department → office),
  3. installs the printers driverless (IPP Everywhere / AirPrint / Microsoft IPP Class Driver) — no vendor
     drivers to hunt for.
"""
import json
import plistlib
import re
import uuid

from ..models import Department, Office, Printer, PrintSettings


def box_host(request):
    host = request.get_host().split(":")[0]
    return host


def printer_urls(host, p):
    return {"name": p.name, "display": p.display_name or p.name, "location": p.location,
            "ipp_url": f"ipp://{host}:631/printers/{p.name}", "ipps_url": f"ipps://{host}:631/printers/{p.name}",
            "http_url": f"http://{host}:631/printers/{p.name}", "colour": p.is_colour, "duplex": p.duplex,
            "mode": p.mode, "kind": p.kind}


def installable(computer=None, office=None):
    qs = Printer.objects.filter(enabled=True, shared=True)
    office = office or (computer.office if computer else None)
    items = list(qs)
    if office is not None:      # this office's printers first, then the rest
        items.sort(key=lambda p: (p.office_id != office.pk, p.name))
    return items


def catalog(host):
    return {
        "offices": [{"id": str(o.pk), "name": o.name} for o in Office.objects.all()],
        "departments": [{"id": str(d.pk), "name": d.path, "office": str(d.office_id or (d.root().office_id or ""))}
                        for d in Department.objects.filter(active=True).select_related("office", "parent")],
        "printers": [printer_urls(host, p) for p in installable()],
    }


def catalog_tsv(host):
    c = catalog(host)
    lines = [f"O\t{o['id']}\t{o['name']}" for o in c["offices"]]
    lines += [f"D\t{d['id']}\t{d['name']}\t{d['office']}" for d in c["departments"]]
    lines += [f"P\t{p['name']}\t{p['display']}\t{p['ipp_url']}\t{p['location']}" for p in c["printers"]]
    return "\n".join(lines) + "\n"


def _ps_str(v):
    return "'" + str(v).replace("'", "''") + "'"


def _sh_str(v):
    return "'" + str(v).replace("'", "'\"'\"'") + "'"


# --------------------------------------------------------------------------- Windows
WINDOWS = r"""<#
  EasyHotSpot printer installer for Windows 10 / 11
  Double-click "Install printers.cmd", or run in PowerShell:
     powershell -ExecutionPolicy Bypass -File ehs-printers.ps1
  Silent mass deployment (GPO / Intune / PDQ):
     ehs-printers.ps1 -Office "Head office" -Department "Finance" -Billing -User jdoe -Silent
#>
param(
  [string]$Office = __OFFICE__,
  [string]$Department = __DEPT__,
  [string]$User = "",
  [string]$FullName = "",
  [switch]$Billing,
  [switch]$NoBilling,
  [switch]$Silent,
  [string[]]$Printers = @()
)
$ErrorActionPreference = "Stop"
$Box = __BOX__
$Key = __KEY__
$DefaultBilling = __BILLING__

function Test-Admin { ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) }
if (-not (Test-Admin)) {
  $args2 = @("-NoProfile","-ExecutionPolicy","Bypass","-File","`"$PSCommandPath`"")
  foreach ($k in $PSBoundParameters.Keys) { $v = $PSBoundParameters[$k]; if ($v -is [switch]) { if ($v) { $args2 += "-$k" } } else { $args2 += "-$k"; $args2 += "`"$v`"" } }
  if (-not $User) { $args2 += "-User"; $args2 += $env:USERNAME }
  Start-Process powershell -Verb RunAs -ArgumentList $args2
  exit
}
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Write-Host ""
Write-Host "  EasyHotSpot printers" -ForegroundColor Green
Write-Host "  Print server: $Box" -ForegroundColor DarkGray
Write-Host ""
$cat = Invoke-RestMethod -Uri "http://$Box/print/api/catalog" -UseBasicParsing

function Pick($title, $items, $current) {
  if ($current -or $Silent -or -not $items) { return $current }
  Write-Host $title -ForegroundColor Cyan
  for ($i = 0; $i -lt $items.Count; $i++) { Write-Host ("  {0,2}. {1}" -f ($i + 1), $items[$i].name) }
  $n = Read-Host "  Number (Enter = skip)"
  if ($n -match '^\d+$' -and [int]$n -ge 1 -and [int]$n -le $items.Count) { return $items[[int]$n - 1].name }
  return ""
}
$Office = Pick "Which office is this computer in?" $cat.offices $Office
$depts = @($cat.departments | Where-Object { -not $Office -or -not $_.office -or (($cat.offices | Where-Object name -eq $Office).id -eq $_.office) })
$Department = Pick "Which department / unit?" $depts $Department
if (-not $User) { $User = $env:USERNAME }
if (-not $Silent -and -not $FullName) { $FullName = Read-Host "  Name of the person using this computer (Enter = skip)" }
$bill = $DefaultBilling
if ($Billing) { $bill = $true } elseif ($NoBilling) { $bill = $false } elseif (-not $Silent) {
  $a = Read-Host ("  Should prints from this computer be billed? (y/n, Enter = " + ($(if ($DefaultBilling) {"yes"} else {"no"})) + ")")
  if ($a -match '^[yY]') { $bill = $true } elseif ($a -match '^[nN]') { $bill = $false }
}
$mac = ""
try { $mac = (Get-NetAdapter | Where-Object Status -eq "Up" | Sort-Object ifIndex | Select-Object -First 1).MacAddress } catch {}
$body = @{ key = $Key; hostname = $env:COMPUTERNAME; os = "windows"; os_version = [Environment]::OSVersion.VersionString;
           mac = $mac; user = $User; full_name = $FullName; office = $Office; department = $Department; billing = $bill } | ConvertTo-Json
$reg = Invoke-RestMethod -Uri "http://$Box/print/api/register" -Method Post -Body $body -ContentType "application/json" -UseBasicParsing
if ($reg.message) { Write-Host ("  " + $reg.message) -ForegroundColor Yellow }

# Windows 10 needs the Internet Printing Client for IPP queues (Windows 11 has it)
try { Enable-WindowsOptionalFeature -Online -FeatureName "Printing-Foundation-InternetPrinting-Client" -All -NoRestart | Out-Null } catch {}

$ok = 0
foreach ($p in $reg.printers) {
  if ($Printers.Count -and -not ($Printers -contains $p.name)) { continue }
  $name = $p.display
  Write-Host ("  Installing " + $name + " ... ") -NoNewline
  try { if (Get-Printer -Name $name -ErrorAction SilentlyContinue) { Remove-Printer -Name $name } } catch {}
  $done = $false
  try { Add-Printer -Name $name -IppURL $p.ipp_url -ErrorAction Stop; $done = $true } catch {}
  if (-not $done) {
    try {
      & rundll32.exe printui.dll,PrintUIEntry /if /b "$name" /r "$($p.http_url)" /m "Microsoft IPP Class Driver" /q /u
      Start-Sleep -Seconds 4
      $done = [bool](Get-Printer -Name $name -ErrorAction SilentlyContinue)
    } catch {}
  }
  if (-not $done) {
    try { Add-Printer -ConnectionName $p.http_url -ErrorAction Stop; $done = $true } catch {}
  }
  if ($done) {
    try { Set-Printer -Name $name -Location $p.location -ErrorAction SilentlyContinue } catch {}
    Write-Host "OK" -ForegroundColor Green; $ok++
  } else { Write-Host "failed" -ForegroundColor Red }
}
Write-Host ""
Write-Host ("  {0} printer(s) installed." -f $ok) -ForegroundColor Green
if ($reg.pin) { Write-Host ("  Your release PIN: " + $reg.pin + "  (keep it private - you type it at the printer)") -ForegroundColor Yellow }
Write-Host ("  Your prints, PIN and balance: http://" + $Box + "/print/")
if (-not $Silent) { Read-Host "  Press Enter to close" | Out-Null }
"""

WINDOWS_CMD = "@echo off\r\ntitle EasyHotSpot printers\r\npowershell -NoProfile -ExecutionPolicy Bypass -Command " \
              "\"$f=Join-Path $env:TEMP 'ehs-printers.ps1'; Invoke-WebRequest -UseBasicParsing -Uri '__URL__' " \
              "-OutFile $f; & $f\"\r\n"


# --------------------------------------------------------------------------- macOS / Linux
UNIX = r"""#!/bin/bash
# EasyHotSpot printer installer for __OSNAME__
#   Double-click (macOS) or run:  bash ehs-printers.sh
#   Silent: OFFICE="Head office" DEPARTMENT="Finance" BILLING=yes SILENT=1 bash ehs-printers.sh
BOX=__BOX__
KEY=__KEY__
OS=__OS__
OFFICE="${OFFICE:-__OFFICE__}"
DEPARTMENT="${DEPARTMENT:-__DEPT__}"
BILLING="${BILLING:-__BILLING__}"
PRINT_USER="${PRINT_USER:-$(id -un)}"
FULL_NAME="${FULL_NAME:-}"
set -e
echo; echo "  EasyHotSpot printers — print server $BOX"; echo
if [ "$(id -u)" != "0" ]; then
  echo "  Administrator password needed to add printers:"
  exec sudo -E PRINT_USER="$PRINT_USER" OFFICE="$OFFICE" DEPARTMENT="$DEPARTMENT" BILLING="$BILLING" FULL_NAME="$FULL_NAME" SILENT="$SILENT" bash "$0" "$@"
fi
command -v lpadmin >/dev/null || { echo "  CUPS is not installed (sudo apt install cups / sudo dnf install cups)"; exit 1; }
CAT="$(curl -fsS "http://$BOX/print/api/catalog?format=tsv")"
pick() {  # $1 title  $2 type letter  $3 filter-office-id
  local title="$1" t="$2" i=0 names=()
  while IFS=$'\t' read -r k id name off; do
    [ "$k" = "$t" ] || continue
    [ -n "$3" ] && [ -n "$off" ] && [ "$off" != "$3" ] && continue
    names+=("$name")
  done <<< "$CAT"
  [ ${#names[@]} -eq 0 ] && return 0
  echo "  $title" >&2
  for n in "${names[@]}"; do i=$((i+1)); echo "   $i. $n" >&2; done
  read -r -p "  Number (Enter = skip): " n </dev/tty
  if [[ "$n" =~ ^[0-9]+$ ]] && [ "$n" -ge 1 ] && [ "$n" -le ${#names[@]} ]; then echo "${names[$((n-1))]}"; fi
}
if [ -z "$SILENT" ]; then
  [ -z "$OFFICE" ] && OFFICE="$(pick 'Which office is this computer in?' O '')"
  OFF_ID="$(printf '%s\n' "$CAT" | awk -F'\t' -v o="$OFFICE" '$1=="O" && $3==o {print $2}')"
  [ -z "$DEPARTMENT" ] && DEPARTMENT="$(pick 'Which department / unit?' D "$OFF_ID")"
  [ -z "$FULL_NAME" ] && read -r -p "  Name of the person using this computer (Enter = skip): " FULL_NAME </dev/tty
  read -r -p "  Bill prints from this computer? (y/n, Enter = $BILLING): " a </dev/tty
  case "$a" in [yY]*) BILLING=yes;; [nN]*) BILLING=no;; esac
fi
HOST="$(hostname -s 2>/dev/null || hostname)"
OSV="$(sw_vers -productVersion 2>/dev/null || (. /etc/os-release 2>/dev/null; echo "$PRETTY_NAME"))"
REG="$(curl -fsS -X POST "http://$BOX/print/api/register?format=tsv" \
  --data-urlencode "key=$KEY" --data-urlencode "hostname=$HOST" --data-urlencode "os=$OS" \
  --data-urlencode "os_version=$OSV" --data-urlencode "user=$PRINT_USER" --data-urlencode "full_name=$FULL_NAME" \
  --data-urlencode "office=$OFFICE" --data-urlencode "department=$DEPARTMENT" --data-urlencode "billing=$BILLING")"
n=0
while IFS=$'\t' read -r k a b c d; do
  case "$k" in
    MSG) echo "  $a";;
    PIN) PIN="$a";;
    P)
      printf "  Installing %s ... " "$b"
      lpadmin -x "$a" 2>/dev/null || true
      if lpadmin -p "$a" -D "$b" -L "$d" -E -v "$c" -m everywhere 2>/dev/null; then echo OK; n=$((n+1))
      elif [ "$OS" = "macos" ] && lpadmin -p "$a" -D "$b" -L "$d" -E -v "$c" \
           -P /System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/PrintCore.framework/Resources/Generic.ppd 2>/dev/null; then echo OK; n=$((n+1))
      elif lpadmin -p "$a" -D "$b" -L "$d" -E -v "$c" -m raw 2>/dev/null; then echo "OK (raw)"; n=$((n+1))
      else echo failed; fi;;
  esac
done <<< "$REG"
echo; echo "  $n printer(s) installed."
[ -n "$PIN" ] && echo "  Your release PIN: $PIN  (keep it private — you type it at the printer)"
echo "  Your prints, PIN and balance: http://$BOX/print/"
[ -z "$SILENT" ] && read -r -p "  Press Enter to close " _ </dev/tty || true
"""


def windows(request, *, key="", office="", dept="", billing=False):
    s = WINDOWS.replace("__OFFICE__", _ps_str(office)).replace("__DEPT__", _ps_str(dept))
    s = s.replace("__BOX__", _ps_str(box_host(request))).replace("__KEY__", _ps_str(key))
    s = s.replace("__BILLING__", "$true" if billing else "$false")
    return s.replace("\n", "\r\n")


def windows_cmd(url):
    return WINDOWS_CMD.replace("__URL__", url.replace("'", "''"))


def unix(request, os_name, *, key="", office="", dept="", billing=False):
    clean = lambda v: re.sub(r'["$`\\]', "", v)        # noqa: E731  (values sit inside "${VAR:-…}")
    s = UNIX.replace("__OSNAME__", "macOS" if os_name == "macos" else "Linux")
    s = s.replace("__BOX__", _sh_str(box_host(request))).replace("__KEY__", _sh_str(key)).replace("__OS__", os_name)
    s = s.replace("__OFFICE__", clean(office)).replace("__DEPT__", clean(dept)).replace("__BILLING__", "yes" if billing else "no")
    return s


def ios_profile(request, printers):
    host = box_host(request)
    payload = {
        "PayloadType": "Configuration", "PayloadVersion": 1, "PayloadIdentifier": f"gm.easyhotspot.print.{host}",
        "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_DNS, f"ehs-print-{host}")).upper(),
        "PayloadDisplayName": "EasyHotSpot printers", "PayloadOrganization": "EasyHotSpot",
        "PayloadDescription": "Adds the office printers to AirPrint on this iPhone or iPad.",
        "PayloadContent": [{
            "PayloadType": "com.apple.airprint", "PayloadVersion": 1,
            "PayloadIdentifier": f"gm.easyhotspot.print.{host}.airprint",
            "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_DNS, f"ehs-airprint-{host}")).upper(),
            "PayloadDisplayName": "AirPrint",
            "AirPrint": [{"IPAddress": host, "ResourcePath": f"printers/{p.name}", "Port": 631, "ForceTLS": False}
                         for p in printers],
        }],
    }
    return plistlib.dumps(payload)


def register_response_tsv(data):
    lines = []
    if data.get("message"):
        lines.append(f"MSG\t{data['message']}")
    if data.get("pin"):
        lines.append(f"PIN\t{data['pin']}")
    for p in data.get("printers", []):
        lines.append(f"P\t{p['name']}\t{p['display']}\t{p['ipp_url']}\t{p['location']}")
    return "\n".join(lines) + "\n"


def dumps(v):
    return json.dumps(v, default=str)
