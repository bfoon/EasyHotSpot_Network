---
title: Calls & messaging (EHS Talk)
icon: bi-telephone
summary: Free calls, messages and voice notes on your Wi-Fi with the EHS Talk app, a support line, desk phones, partner sites by site code, and real phone numbers through an outside line.
pages: /talk/
---

EHS Talk turns the box into a phone system for your customers and your staff. People on your Wi-Fi call and message
each other, send voice notes and pictures, and reach your **support line**, all through the box, so none of it uses
anyone's internet data. Ordinary office phones work too. Partner sites in Boxes together reach each other's numbers.
With an **outside line** (a SIP trunk from your phone company), the plans you choose can also call real phone numbers.

Turn it on in **System › Modules › Calls & messaging**, then press **Apply**: that starts the call server (Asterisk)
and opens its ports. The pages are under **Calls & messaging**.

## The app for your customers {#talk-app}
<!-- pages: /talk/ · keys: talk app whatsapp calls messages voice notes customers download apk install browser web app qr code -->

Customers open **https://&lt;the box&gt;/talk/app/** on your Wi-Fi. [[Calls & messaging › Calls overview]] shows the
address and a QR code to print beside your prices. There is nothing to install: they sign in with their **voucher code**
or **member login**, or as a **visitor** if you allow it, and type the name others will see.

- **Chats**: messages with ✓ sent and ✓✓ read ticks, **voice notes** (hold the microphone), pictures and files.
  Messages wait on the box when the other phone is off.
- **Calls**: tap the phone icon in a chat, or use the **keypad**. Missed and unanswered calls offer to leave a voice note.
- **Support**: pinned at the top. It writes to, or calls, your support line.
- **You**: their number (and how other sites dial it), share it, choose whether people can find them by name, test the
  sound (**600**).

The box makes its own certificate, so the browser warns the first time. Customers tap *Advanced → Continue* once; the
microphone (calls, voice notes) only works on that secure address. Messages work everywhere.

**The Android app.** Build the EHS Talk app from `mobile_talk/` in the repository and upload the `.apk` on
[[Calls & messaging › Calls overview]]. Customers then download it from `/talk/app.apk` (the web app links to it). It
signs in the same way and needs no certificate warning.

## Numbers and dialling {#talk-numbers}
<!-- pages: /talk/, /talk/people/ · keys: number extension dial dialling plan numbering 100 support 600 echo site code partner number -->

Everyone gets a short number the first time they sign in. Staff get 1000–1999, desk phones 2000–2999 and customers
3000–9999. A member keeps their number for good; a voucher customer keeps theirs while the voucher lasts.

| Dial | Reaches |
|---|---|
| **100** | the support line: every phone marked "support line" rings at once |
| **3456** | someone on this box |
| **34 3456** | someone at partner site 34 (its two-digit site code, then the number) |
| **34 100** | partner site 34's support line |
| **600** | sound test: you hear yourself |
| **7012345**, **+44…**, **00…** | a real phone number (only with the outside line, for the plans allowed) |

[[Calls & messaging › Numbers & people]] lists every number. There you can rename people, mark who rings for the support
line, switch a number off, and give a box user (staff) a number.

## What each plan may do {#talk-plans}
<!-- pages: /talk/settings/ · keys: plan access free calls who can call support only real numbers visitors guests without voucher matrix talk settings -->

[[Calls & messaging › Talk settings]] has a grid: one row per plan, plus **people without a voucher** and **staff and
desk phones**. Each row gets one of:

- **No calls or messages**
- **Only the support line**: a good default for visitors; people can ask how to buy a voucher.
- **On the Wi-Fi and partner sites**: everyone on this box and at partner sites.
- **Also real phone numbers**: needs the outside line.

A customer can always do at least what visitors can. When a voucher runs out, its number falls back to the visitors'
row within half a minute. The plan form (**Hotspot › Plans**) has the same choice.

Also in the settings: the **site code** (two digits, different at every site), the support line's name and how long
it rings, the networks where calling works, the largest file, how long messages are kept, and whether new customers can
be found by name. (Each person can change that last one in the app.)

## The support line and the inbox {#talk-support}
<!-- pages: /talk/support/ · keys: support line inbox help desk customer service answer messages broadcast announcement message everyone promotion -->

Calls to **100** ring every phone marked **support line** at once: staff in the EHS app, desk phones, and anyone you
tick in [[Calls & messaging › Numbers & people]]. Calls from your outside number land there too.

Messages to support land in [[Calls & messaging › Support inbox]] and in the EHS app. Any staff member answers, and the
customer sees the answer from "Support" with the name of whoever wrote it.

**Message everyone** sends one message from the support line to every customer online now, or to every customer with
a number. Use it for "Double data tonight" or "Maintenance at 2 am".

## Desk phones {#talk-phones}
<!-- pages: /talk/phones/ · keys: desk phone ip phone sip phone yealink grandstream softphone zoiper linphone register reception -->

[[Calls & messaging › Desk phones]] adds an ordinary IP phone or a softphone (Yealink, Grandstream, Fanvil, Cisco SPA,
Zoiper, Linphone, MicroSIP…). Give it a name and the network it is plugged into. The box then shows its setup card:
server, port 5060 UDP, user name, password. Type those into the phone's web page. A phone ticked **support line** rings
for 100.

## Partner sites {#talk-sites}
<!-- pages: /talk/sites/ · keys: partner sites other branch call another site site code route trunk between boxes boxes together tunnel -->

Boxes paired in **Boxes together** (team members and partner sites) find each other by themselves. Every few minutes
they say hello over the team's signed, encrypted wire and tell each other their site code.
[[Calls & messaging › Partner sites]] lists what each code reaches. **Check now** asks again at once.

A call to **34 3456** goes from this box to site 34 over the link the two boxes already share: their relay tunnel if
they have one, else their network. The person called sees the caller's number with this site's code in front, so
calling back just works. Messages and voice notes travel the team wire, and wait if the other site is away.

Two sites must not use the same code: the page warns you, and the box never routes to its own code.

## The outside line {#talk-trunk}
<!-- pages: /talk/trunk/ · keys: outside line sip trunk africell qcell gamtel voip provider pstn real phone numbers caller id price per minute inbound did -->

[[Calls & messaging › Outside line]] connects a SIP trunk from your phone company or a VoIP provider. Enter the
provider's server, user name, password, your number (caller ID) and the country code for 7-digit numbers. Then press
**Apply**: the firewall lets only the provider's addresses in.

- **Calling out**: only plans set to *Also real phone numbers*, and staff.
- **Calls in**: ring the support line, or any number you choose.
- **Costs**: with a price per minute, every outside call in the [[Calls & messaging › Call log]] shows what it cost.

## The call log {#talk-calls}
<!-- pages: /talk/calls/, /talk/ · keys: call log history cdr minutes who called missed calls answered cost report -->

[[Calls & messaging › Call log]] lists every call: who called whom, local, partner, outside, support or incoming,
answered or not, how long, and the cost of outside calls. [[Calls & messaging › Calls overview]] shows who is signed in
right now, the calls going on, and today's totals.

## The EHS app for staff {#talk-ehs-app}
<!-- pages: /talk/ · keys: ehs app staff phone calls intercom call customers call staff support inbox mobile -->

The EHS app (phone app module) has a **Calls** tab. Staff get their own number. From the tab they can:

- call and message customers, and see who is online now with their numbers;
- call other staff and partner sites;
- answer the support line and the support inbox.

The calls go through the app's private tunnel to the box, so staff can be anywhere.

## When something does not work {#talk-trouble}
<!-- pages: /talk/ · keys: calls not working calls not going through could not sign in 403 forbidden no sound one way audio microphone not ringing call server not running asterisk certificate could not install asterisk dpkg error chan_sip websocket -->

- **"Calls: could not sign in" in the app, or "the apps can't sign in yet" here**: the apps reach the call server
  through a WebSocket. The asterisk package on Ubuntu (and Asterisk 18 and 20 in general) also loads an old SIP
  driver that takes that WebSocket for itself, and then every app is turned away. The box keeps its own list of what
  the call server loads, without that driver, and restarts the call server once as soon as no call is going on —
  within a few minutes, by itself. Desk phones don't use the WebSocket and are not affected.

- **"Call server not running"**: the box starts it again by itself within a minute or two (see
  [Self-healing](help:self-healing)). If it won't start, [[System › Self-healing]] shows its last error and has a
  **restart** button for it; `sudo systemctl status asterisk` shows the same on the box.
- **The update log said "could not install asterisk"**: the call server itself is not installed, so nothing can start
  it. Open [[System › Terminal]] and type `ehs update refresh`: the box finishes the install (keeping its own call
  server files) and starts it. The log says why if it still can't — "offline?" only when the box really can't reach the
  package servers.
- **The app says "Open the secure address"**: open `https://<the box>/talk/app/` and accept the warning once. Browsers
  only give the microphone to secure pages.
- **It rings nowhere**: the person isn't signed in right now (the app must be open, or the desk phone switched on).
  Leave a voice note instead: it waits for them.
- **No sound**: check that the network is ticked in the Talk settings (and press **Apply**). The box carries all the
  sound itself; devices never talk to each other directly.
- **A partner site isn't listed**: the module must be on there too, then press **Check now**.
