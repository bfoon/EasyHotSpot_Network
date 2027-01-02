# EHS Business Apps

The office side of an EasyHotSpot box as a program for Windows and Linux: every app and every file in a tab, with the files on this computer, at the
desk, away from it, and without internet.

* **Home** is the first tab: the apps this person may open, what was used last, what waits (`apps/files/suite.py`, `/files/apps/`).
* **Near, away, off.** The pages always have the address of the box. When it answers on this network they come from there. When it does not, but its
  door is open (*System, Open from anywhere*), they come through TapTap with this computer's own key. The first connection may be made there too: type
  the TapTap address, knock, and sign in. `src/steady.js` decides when a line is really gone: a busy box that answers late is not. When nothing answers, `src/local.js` answers
  in its place, from the files on this computer.
* **The folder** (`~/EHS Business Apps`) and the box are kept the same by `src/sync.js`. Files are compared by content. Two versions both stay. A change
  wins over a deletion. Deletions go to a bin, and many at once are asked about.
* **Back again:** what was written goes out first, then the open pages go on with the box, where possible without loading again (`land` in `src/main.js`).

| File | What it does |
|---|---|
| `src/main.js` | the window, the sign-in, near/away/off, downloads |
| `src/route.js` | which address belongs in which tab, and what goes to the browser |
| `src/sync.js`, `src/remote.js` | the folder and the box, and the calls between them |
| `src/local.js`, `src/kit.js`, `src/pages/` | the office without the box: answers, the editors' pages kept here, our own file pages |
| `src/discovery.js`, `boxapi.js`, `store.js`, `steady.js` | the same files as in `../ehs-connect` (a test compares them): change both |
| `renderer/icons/` | written by `tools/suite-icons.py`, as is `static/suite/icons/` |

**Meeting Notes**: the list is one tab, each meeting another (the box looks at the version in the browser name: 1.3 and later). A page that must not
be closed or loaded again without asking says so with `window.EHSBUSY()`. It may also hear what the computer plays (`setDisplayMediaRequestHandler` in `src/main.js`). Electron gives that sound on Windows only.

What it trusts: the box's certificate, remembered the first time; at the TapTap address the usual public ones. The app keeps no password. Cookies and
the key stay in the app's own store. The files in the folder are not encrypted.

## Build

    npm install
    npm test               # ROUNDS=400 npm test: more of the random sync test
    npm run dist:linux     # dist/*.AppImage and *.deb
    npm run dist:win       # dist/*.exe (installer + portable), on Windows or via GitHub Actions

GitHub Actions (`.github/workflows/ehs-business.yml`) builds both on every push touching this folder. A tag `business-v1.0.0` makes a Release.
The box needs the update that brings `/files/apps/`.
