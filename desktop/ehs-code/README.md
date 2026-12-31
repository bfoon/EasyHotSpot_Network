# EasyCode

The editor in an EasyHotSpot box as a program for Windows and Linux: a tab for each project, the project in a folder on this computer, a terminal
of this computer under it, at the box, away from it, and without internet.

* **Projects** is the first tab: every project of the box, a new one from a sentence, and which ones are on this computer.
* **Near, away, off.** The pages always have the address of the box. When it answers on this network they come from there. When it does not, but its
  door is open (*System, Open from anywhere*), they come through TapTap with this computer's own key. When nothing answers, `src/local.js` answers in
  its place, from the folder on this computer. The first connection may be made through TapTap too: type its address, knock, and sign in.
  `src/steady.js` decides when a line is really gone: a busy box that answers late is not.
* **The folder** (`~/EasyCode/<project>`) and this person's desk in the box are kept the same by `src/folder.js`: compared by content. Changes in
  different lines of one file go together (`src/merge.js`); changes in the same lines both stay, in two files. A change wins over a deletion.
  `node_modules`, `.venv`, `.git` and other things tools make stay where they are.
* **Commits without the box** wait in a row and are made in the box in their order. One that no longer fits stays as a change, and that is said.
* **The terminal** (Ctrl+J) runs on this computer, in the project's folder (`src/term.js`). Only this window's own frame can open one or write into it:
  a page of the box has no way to it.

| File | What it does |
|---|---|
| `src/main.js` | the window, the sign-in, near/away/off, downloads |
| `src/route.js` | which address belongs in which tab, and what goes to the browser |
| `src/folder.js`, `merge.js`, `wire.js` | the folder and the desk (`apps/ide/desk.py`), and the calls between them |
| `src/local.js`, `src/kit.js` | the editor without the box: its answers, and its scripts kept here |
| `src/discovery.js`, `boxapi.js`, `store.js`, `steady.js` | the same files as in `../ehs-connect` (a test compares them): change them there too |
| `renderer/vendor/` | xterm.js, as in `static/vendor/xterm` |

What it trusts: the box's certificate, remembered the first time; at the TapTap address the usual public ones. The program keeps no password. Cookies
and the key stay in its own store. The files in the folders are not encrypted.

## Build

    npm install
    npm test
    npm run dist:linux     # dist/*.AppImage and *.deb
    npm run dist:win       # dist/*.exe (installer + portable), on Windows or via GitHub Actions

The terminal is `@lydell/node-pty`, which brings its Windows and Linux parts ready made: nothing is compiled. To build for Windows on Linux, its
Windows part must be there too: `npm install --no-save --force @lydell/node-pty-win32-x64@1.1.0`.

GitHub Actions (`.github/workflows/ehs-code.yml`) builds both on every push touching this folder. A tag `code-v1.0.0` makes a Release.
The box needs the update that brings `/ide/-/data/`.
