# EHS Chat, EHS Meeting Notes, EHS Photos, EHS Files and EasyProtect

Five apps for Android (8 and newer) and iPhone (iOS 16 and newer) from one source. The screens are `static/pocket/`, the same ones the box shows in a browser at
`/pocket/chat/`, `/pocket/meet/`, `/pocket/photos/` and `/pocket/files/`. What a browser cannot do is plain Java in `java/` and Swift in `ios/`, with no libraries.

| File | What it does |
|---|---|
| `Net` | The way to the box: near with its own certificate, away through TapTap, uploads that go on after a break |
| `Seek` | Finds the box on the network |
| `Gallery`, `Sync`, `Timer`, `Work` | Photos to the box, also while nobody looks |
| `Disk`, `Carry`, `Seal` | The phone's files, the bin, moving to and from the box, the safe |
| `Ears`, `Line`, `Said` | EHS Chat's open line to the box (`ehs-line`, `apps/chat/server.py`), the signs for messages and calls, and answers given in them. No push service of another company |
| `Hear` | Meeting Notes keeps the microphone while the screen is dark, with a sign at the top |
| `Guard`, `Names` | EasyProtect's gate: a VPN that stays on the phone and sees only questions for internet names |
| `Look`, `Cloak` | EasyProtect looks at the network, the phone, the apps, and behind a link |
| `Wake`, `Tile` | The gate after a restart, and the button beside the torch |
| `Main`, `Bridge`, `Serve`, `Page`, `Give` | The window, what its screens may ask, what they load, pages of the box, sharing |

Build: `python3 phone/build.py` (its first lines say what it needs). GitHub does it on every push (`phone-apps.yml`). For a new version change
`VERSION`: phones only take a higher one.

Java here has no lambdas, so that the small tools of Ubuntu can build it too. Tests: `test/run.sh` (files, bin, zip, safe, the gate), `node test/links.js`
(traps in links and messages), `node test/voice.js` (the sound of calls), `node test/cut.js` (where Meeting Notes cuts speech) and `test/Drive.java` (network, against a running box).

## iPhone

`ios/Sources` has the same parts in Swift. On a Mac: `python3 phone/ios/prepare.py`, then `xcodegen` in `phone/ios`, then open the project. GitHub builds
it without a signature (`iphone-apps.yml`; its first lines say how the apps get onto an iPhone). `ios/Test/main.swift` tries `Net.swift` on Linux:
`swiftc -swift-version 5 phone/ios/Sources/Net.swift phone/ios/Test/main.swift -o drive && ./drive ADDRESS USER PASSWORD`.

EHS Chat: the screens are `chat.js` (lists, pages), `chat-room.js` (one conversation), `chat-cards.js` (what a message can be), `chat-call.js` and `voice.js` (calls). Calls send sound through
the box at once; two phones on one Wi-Fi then find the direct way (WebRTC without any outside server). An iPhone rings only while the app is open: iOS wakes
closed apps only through Apple.

Meeting Notes: the screens are `meet.js` (first page, planning, ears of the box), `meet-room.js` (one meeting), `meet-pen.js` (the AI pen) and `meet-ears.js` (the microphone, cut at pauses; pieces wait on the phone while
the box is away). The same screens are `/files/meetings/` on a laptop. What the box does with a piece: `apps/meetings/server.py`.

Lists of dangerous names: hagezi Threat Intelligence Feeds, durablenapkin scamblocklist, StevenBlack hosts. The phone loads them from GitHub by itself.

Place names: [GeoNames](https://www.geonames.org), CC BY 4.0 (`apps/pocket/data/places.tsv.gz`).
