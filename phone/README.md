# EHS Photos, EHS Files and EasyProtect

Three apps for Android (8 and newer) and iPhone (iOS 16 and newer) from one source. The screens are `static/pocket/`, the same ones the box shows in a browser at
`/pocket/photos/` and `/pocket/files/`; What a browser cannot do is plain Java in `java/` and Swift in `ios/`, with no libraries.

| File | What it does |
|---|---|
| `Net` | The way to the box: near with its own certificate, away through TapTap, uploads that go on after a break |
| `Seek` | Finds the box on the network |
| `Gallery`, `Sync`, `Timer`, `Work` | Photos to the box, also while nobody looks |
| `Disk`, `Carry`, `Seal` | The phone's files, the bin, moving to and from the box, the safe |
| `Guard`, `Names` | EasyProtect's gate: a VPN that stays on the phone and sees only questions for internet names |
| `Look`, `Cloak` | EasyProtect looks at the network, the phone, the apps, and behind a link |
| `Wake`, `Tile` | The gate after a restart, and the button beside the torch |
| `Main`, `Bridge`, `Serve`, `Page`, `Give` | The window, what its screens may ask, what they load, pages of the box, sharing |

Build: `python3 phone/build.py` (its first lines say what it needs). GitHub does it on every push (`phone-apps.yml`). For a new version change
`VERSION`: phones only take a higher one.

Java here has no lambdas, so that the small tools of Ubuntu can build it too. Tests: `test/run.sh` (files, bin, zip, safe, the gate), `node test/links.js`
(traps in links and messages) and `test/Drive.java` (network, against a running box).

## iPhone

`ios/Sources` has the same parts in Swift. On a Mac: `python3 phone/ios/prepare.py`, then `xcodegen` in `phone/ios`, then open the project. GitHub builds
it without a signature (`iphone-apps.yml`; its first lines say how the apps get onto an iPhone). `ios/Test/main.swift` tries `Net.swift` on Linux:
`swiftc -swift-version 5 phone/ios/Sources/Net.swift phone/ios/Test/main.swift -o drive && ./drive ADDRESS USER PASSWORD`.

Lists of dangerous names: hagezi Threat Intelligence Feeds, durablenapkin scamblocklist, StevenBlack hosts. The phone loads them from GitHub by itself.

Place names: [GeoNames](https://www.geonames.org), CC BY 4.0 (`apps/pocket/data/places.tsv.gz`).
