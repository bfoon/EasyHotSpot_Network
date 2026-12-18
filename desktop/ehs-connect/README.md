# EHS Connect

WinBox-style desktop app for EasyHotSpot boxes — Windows and Linux.

* **Finds boxes by itself.** Every box answers (and announces itself every 30 s) on UDP 5680 on its office/WAN
  side — never on a hotspot network. Boxes behind a router (e.g. 10.10.10.0/29 behind TapTap K) are found with
  *Find boxes behind a router*: type the network or a range and it asks each address.
* **Signs in with the box's admin user name and password.** Over HTTPS, with the box's certificate pinned the first
  time; a different certificate later is refused (someone else may be answering at that address) until you accept it.
* **One tab per box**, each with its own session; quick buttons for Network, Hotspot, MikroTik, Updates, Terminal.
* **Saved boxes** in groups, with live up/down dots and a notification when a box drops off or comes back.
  "Remember password" uses the Windows / Linux key store (never plain text).
* Ctrl+K search · F5 look again · Ctrl+W close tab · double-click a saved box to connect.

## Build

    npm install
    npm test
    npm run dist:linux     # dist/*.AppImage and *.deb
    npm run dist:win       # dist/*.exe (installer + portable) — on Windows, or via GitHub Actions

GitHub Actions (`.github/workflows/ehs-connect.yml`) builds both on every push touching this folder
(Actions › run › Artifacts). Push a tag `connect-v1.0.0` to publish them as a Release.

The box needs the matching box update (desktop API + `ehs-discover` service).
