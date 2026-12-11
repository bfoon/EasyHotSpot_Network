# EasyHotSpot phone app & secure tunnel

Turn it on in **System → Modules → Phone app & secure tunnel**, then press **Apply**. Apply creates the
WireGuard interface `ehs-link` and opens its UDP port (51821) on the internet links and the office
network. Then go to **System → Phone app & tunnel**.

## Pair a phone

Enter a name and choose *Full control* or *View only*, then press **Pair**. The page shows two QR codes,
valid for 15 minutes:

| QR | For | What happens |
|---|---|---|
| EasyHotSpot app | Android app (`mobile/`, built by GitHub Actions) | The app builds its own tunnel and chooses the path |
| WireGuard | The free WireGuard app (iPhone, Android, Windows, Mac) | Switch it on, then open `http://<tunnel address>/m/` |

Press **Done** once the phone has scanned. That wipes the phone's private key from the box. **Revoke**
cuts a phone off for good.

Each phone has its own key and tunnel address. The app's token works **only** from that phone's tunnel
address: WireGuard guarantees that traffic from that address was encrypted with that phone's key. A
copied token is useless anywhere else.

## How the phone reaches the box

Press **Check now** to see which paths work. The box also re-checks every 30 minutes.

| Path | When it works |
|---|---|
| Office network | The phone is on the box's LAN or management network |
| Internet, direct | A WAN link has a public address, or the box opened the port on the ISP router (UPnP / NAT-PMP), or you gave a dynamic-DNS name |
| Relay | Always, including behind carrier NAT and 4G routers |

The check uses STUN to learn the address the internet sees, and detects *symmetric NAT* (where only a
relay works). It also explains why a direct path fails, for example "Carrier NAT: the router's address
is not the internet address".

The app tries the paths in order. It keeps the first one where the box really answers through the
tunnel. When the phone moves between Wi-Fi and mobile data, it finds a path again.

## Relays

The relay copies WireGuard packets between the phone and the box. It never sees inside them, and it drops
anything that is not shaped like WireGuard.

- **Your own**: download `ehs-relay.zip` from the page and run `sudo sh install-relay.sh relay.example.com`
  on any small VPS. Then enter the printed control address and secret. Requests are signed with
  HMAC-SHA256, so the secret never crosses the network. One relay can serve many boxes or customers
  (`--secrets-file`, *Tenant*).
- **TapTap**: boxes connected to TapTap need nothing else; their TapTap token is the credential.
  On the TapTap server, use `docker-compose.relay.yml` and `TAPTAP_RELAY_ENABLED=1`.

Each phone gets its own pair of UDP ports, and they stay the same after restarts. The box keeps its side
open with a keepalive every 25 seconds. When a phone has been quiet for a while, the box puts the relay
path back automatically.

## Reaching the office network

*Phones may reach the office network* routes the office LAN through the tunnel and masquerades the
traffic, so cameras, printers and PCs become reachable from the phone.

## Getting the Android app

The box keeps the newest Android app itself. It fetches the newest `app-v…` release from your GitHub
repository every 6 hours, and keeps it only if the file matches its SHA-256. Phones then download it
from the box, with no Play Store and no internet needed. To get it:

- **Login page**: *Get the EasyHotSpot app* (shown once the app is on the box).
- **After signing in**: user menu → *Get the phone app*.
- **Download page**: `http://<box>/m/get/`, with a QR code so a phone can open it from a computer screen.

An offline box can be given the app with **Upload .apk** on System → Phone app & tunnel.

Updates install over the old app only when every APK is signed with the same release key. Make the key
once with `bash mobile/tool/make_keystore.sh` and add the four GitHub secrets it prints (details in
`mobile/README.md`). Until then each build uses a temporary key, and phones must uninstall the old app
(and pair again) to install a new one.

The GitHub workflow uses Google's Maven Central mirror and a Gradle cache, and retries with pauses. This
gets the build past the "429 Too Many Requests" errors that shared GitHub runners often hit. To use the
mirror on your own computer: `cp mobile/tool/maven-mirror.gradle ~/.gradle/init.d/`.

## The web app (/m/)

`http://<box>/m/` is an installable app for any phone (**Add to Home screen**). It works on the office
network, or through the WireGuard app from anywhere. It offers: overview, clients (disconnect), selling
vouchers (with the share sheet), alerts with notifications, Shield (block or unblock), print jobs
(release or cancel), modules, Apply and Reboot. Operators can use it to sell vouchers.

## Mobile API (`/api/v1/m/`)

`me`, `overview`, `live`, `sales?days=N`, `clients`, `clients/<id>/kick`, `plans`, `vouchers` (POST
`{plan, quantity}`), `vouchers/<code>`, `alerts`, `alerts/<id|all>/ack`, `events?since=<iso>`, `shield`,
`shield/block|unblock`, `printing`, `printing/jobs/<id>/release|cancel`, `modules`,
`modules/<key>`, `system/apply|reboot` (`{"confirm": true}`).

Authentication is `Authorization: Link <token>` through the tunnel, or a signed-in session.

## Files

| What | Where |
|---|---|
| Interface config (root only) | `/etc/wireguard/ehs-link.conf` |
| Box key | `/etc/easyhotspot/link/box.key` |
| Relay | `relay/ehs_relay.py`, `relay/install-relay.sh` |
| Android app | `mobile/` (built by `.github/workflows/mobile-app.yml`) |

## Cameras (CCTV)

With the box's CCTV module on, *More › Cameras* opens the cameras (people with the role **CCTV & alarms only**
go straight there):

- **Live**: every camera, a new picture every second and full video when you open one. Video is HLS (fMP4, so
  H.265 cameras work on phones that decode it) from the box's streaming engine at
  `/cctv/rtc/api/stream.m3u8?src=…&mp4&t=<token>` — the token comes from `GET /api/v1/cctv/token` because video
  players cannot add the `Link` header to every segment request; it is signed by the box and lasts a few hours.
  Pinch to zoom, PTZ, light, siren, bookmark, the last 30 seconds.
- **Alarms**: the app asks `GET /api/v1/cctv/alarms?since=…` every 5 seconds while it is open; a new alarm vibrates
  and opens a sheet with the camera live, *Seen* and *Play back*. Alarms also arrive in the box's own event feed
  (the snackbars of the main screen) and, with Telegram set up, as a photo message even when the app is closed.
- **Events**: search in plain words, filters, pictures, *Play* (the recordings stream with Range, so seeking works).
- **Arm**: Disarmed / Home / Away / Night, for a time or until the schedule changes it, with the PIN when one is set.

Everything goes through the private tunnel; the cameras are never opened to the internet. The CCTV API is the same
for the web pages and the app (`/api/v1/cctv/…`, `Authorization: Link <token>` from the phone).
