# EHS Connect

The app for Windows and Linux. It finds your EasyHotSpot boxes. Press one, and it stays open until you sign out.

* **It finds them by itself.** Every box answers (and says it is there every 30 s) on UDP 5680, on its office or WAN side, never on a hotspot
  network. When nobody answers the call, the app knocks at each address of the network this computer is on. A box behind a router:
  *Somewhere else?*, then its address or a network such as `10.10.10.0/29`.
* **A new box** has a gold sign. Press it, and its setup gate opens (`apps/core/gate.py`).
* **You sign in once.** Each box has a store of its own in the app (`persist:` partition), and the box keeps a sign-in from this app for 400 days
  (`apps/core/desktop.py`, `stay`). So it is still open after a restart of the app or the computer. It closes when you sign out, in the page or
  with a right-click on its place. A new password ends it too. The app keeps no password.
* **Every open box has its place on the left**, with a light: green, or red when it does not answer. **+** opens another one.
  Ctrl+Tab, Ctrl+1 to 9, Ctrl+T. Pull them into another order.
* **A box that goes away** is tried again until it is back, and opens where you were. When its address changes, the app follows it.
* **The certificate** of a box is its own (self-signed), so the app remembers it. Another one at the same address: the app does not open it and asks.

## Build

    npm install
    npm test
    npm run dist:linux     # dist/*.AppImage and *.deb
    npm run dist:win       # dist/*.exe (installer + portable) — on Windows, or via GitHub Actions

GitHub Actions (`.github/workflows/ehs-connect.yml`) builds both on every push touching this folder
(Actions › run › Artifacts). Push a tag `connect-v1.0.0` to publish them as a Release.

The box needs the matching box update (desktop API + `ehs-discover` service).
