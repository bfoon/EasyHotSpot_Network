# EHS Photos and EHS Files

Two Android apps (Android 8 and newer) from one source. The screens are `static/pocket/`, the same ones the box shows in a browser at
`/pocket/photos/` and `/pocket/files/`; iPhones use those. What a browser cannot do is plain Java in `java/`, with no libraries.

| File | What it does |
|---|---|
| `Net` | The way to the box: near with its own certificate, away through TapTap, uploads that go on after a break |
| `Seek` | Finds the box on the network |
| `Gallery`, `Sync`, `Timer`, `Work` | Photos to the box, also while nobody looks |
| `Disk`, `Carry`, `Seal` | The phone's files, the bin, moving to and from the box, the safe |
| `Main`, `Bridge`, `Serve`, `Page`, `Give` | The window, what its screens may ask, what they load, pages of the box, sharing |

Build: `python3 phone/build.py` (its first lines say what it needs). GitHub does it on every push (`phone-apps.yml`). For a new version change
`VERSION`: phones only take a higher one.

Java here has no lambdas, so that the small tools of Ubuntu can build it too. Tests: `test/run.sh` (files, bin, zip, safe) and `test/Drive.java`
(network, against a running box).

Place names: [GeoNames](https://www.geonames.org), CC BY 4.0 (`apps/pocket/data/places.tsv.gz`).
