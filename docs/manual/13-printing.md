---
title: Print server
icon: bi-printer
summary: Shared printers with PIN release, pay-to-print vouchers, budgets, quotas and cost reports.
pages: /printing/ /print/
---

The box can run your printers: every job is counted, costed and charged to the right department or person, and printed
straight away, on a PIN, or when a voucher is paid.

## Turn on the print server and add a printer {#print-setup}
<!-- pages: /printing/ /printing/printers/ /printing/settings/ · keys: print server turn on printer add ipp cups who can print -->

1. Turn on [[System › Modules]] › *Print server* and press **Apply** (it starts the print service and opens printing to
   the LAN and management networks).
2. In [[Printing › Print overview]] press **Add printer**, type its address and press **Connect** to find it.
3. In [[Printing › Print settings]] choose *who can print*; add the hotspot network for public printing.

## How a job goes through {#print-flow}
<!-- pages: /printing/jobs/ · keys: print queue job held release pages cost colour smart colour policy duplex -->

Every queue **holds** each job. The box counts its pages and measures the ink on each — a "colour" page with no colour
is billed as black & white. It matches the job to its computer, department and person, applies your rules (always black
& white, double-sided, a largest-job limit), and then prints at once (**Direct**) or waits for a **PIN** or a
**voucher**. A job that fails at the printer is refunded. [[Printing › Print queue]] shows every job; release or cancel
one there or with `ehs print release 123`.

## Release modes: direct, PIN, voucher, follow-me {#print-release}
<!-- pages: /printing/printers/ · keys: secure release pin pay to print voucher follow me pool release at printer -->

| Mode | For | How people print |
|---|---|---|
| Direct | office printers | prints at once |
| Secure release (PIN) | confidential documents | at the printer, scan the QR sticker or use the tablet and type their PIN |
| Pay to print | library, café, campus, hotspot | type a print voucher at the printer or on *My prints* |
| Follow-me pool | several printers | print once, release at whichever printer you walk to |

People find their personal PIN on `http://<box>/print/`.

## Install the printers on computers and phones {#print-install}
<!-- pages: /printing/install/ /printing/computers/ · keys: install printers windows mac linux iphone android airprint mopria driver gpo intune -->

[[Printing › Install printers]] has one-click installers for **Windows** (no vendor drivers needed; silent options for
GPO and Intune), **macOS** and **Linux**. iPhones and iPads find the printers with AirPrint; Android uses its built-in
print service or Mopria. Anyone can also upload a PDF or photo on `http://<box>/print/`. Installers ask for the office,
department and person, and register the computer in [[Printing › Computers]].

## Who pays: departments, people and vouchers {#print-billing}
<!-- pages: /printing/departments/ /printing/users/ /printing/vouchers/ · keys: billing chargeback department budget quota prepaid balance print vouchers print packs -->

- [[Printing › Offices & departments]] — departments can have a **monthly budget** and a **page quota**.
- [[Printing › Print users]] — each person is *Free*, *Prepaid* (their balance) or billed to their *Department*, with
  an optional quota.
- [[Printing › Print vouchers]] — batches of money or page credit, printed as cards with QR codes. Sell **print packs**
  online with your mobile-money gateway on `http://<box>/print/`.

## Costs, reports and monthly statements {#print-reports}
<!-- pages: /printing/analytics/ /printing/statements/ · keys: analytics costing reports statements chargeback monthly co2 trees heat map toner -->

[[Printing › Analytics & costing]] shows pages, colour, double-sided share, real cost, billed amount and margin by
office, department, person, computer and printer, with savings hints ("N sheets would have been saved by double-sided
printing"). [[Printing › Statements]] are monthly chargebacks per department, e-mailed to managers on the 1st. Printer
toner and paper problems raise alerts.

## Print near you: host a shop's printer {#print-near-host}
<!-- pages: /printing/market/ /printing/market/host/ · keys: print near you host printer provider shop hosted printer fixed ip mac no internet bypass gps location map price per page discount wifi cable phone app -->

A shop keeper (the **provider**) can put their printer on your network. Customers find it on the portal, pay, and
collect their pages at the shop. Open [[Printing › Print near you]] and press **Host a printer**, or use the phone app
(**More › Print near you**), which takes the GPS position by itself.

Do it at the provider's shop, with your team:

1. **Whose printer**: the provider's business name, phone and Wave number.
2. **Connect it and pick it.** Plug the printer into your network with a cable, or join it to your hotspot Wi-Fi from
   the printer's own menu. Press **Look again**: devices that look like printers are listed first. Pick it and the
   box asks it whether it really is a printer.
3. **Where it is.** Stand at the printer and press **Use my GPS**, or click the map. Add how to find it ("next to the
   pharmacy, blue door") and the opening hours.
4. **Prices**: black & white and colour per page, and a discount from a number of pages (for example 20% from 10
   pages).

Hosting does four things at once: the address the printer has becomes its **fixed address**; the printer is allowed
**on your network only, with no internet**; a print queue is made for it; and it appears to customers. Press **Apply**
afterwards. On a plain `http://` page a browser will not share GPS: open the box with `https://`, click the map, or
use the phone app.

Each provider gets a **desk**: a page with a QR code and a PIN (shown on the Print near you page). They keep it open
on the shop's phone or computer. It shows orders on their way with a sound, takes the pickup code, and lets them
switch the shop open or closed and change their prices.

Switch the service on with **Switch on**, and tell the box where your hotspot is (the blue dot): customers whose
phone shares no GPS are measured from there.

## Print near you: what the customer does {#print-near-customer}
<!-- pages: /print/find/ · keys: customer print portal upload file stays on phone pages select colour black white nearest cheapest distance map direct me pickup code wave cash collect -->

On the portal the customer taps **Print near you** (on TapTap portal pages: the **Print near you** block in Portal
Studio).

1. They choose a PDF or a photo. **It is not uploaded**: it stays in their browser, where the pages are counted. For
   a PDF they can tap the pages they want.
2. They choose black & white or colour, and copies.
3. They see the printers that can do it, nearest first, with the price (discount included), the distance and the
   walking time. **Closest** and **Cheapest** are marked. With colour, only colour printers are listed.
4. They open one to see it on the map and choose **Wave** or **cash**, then get a 6-digit **pickup code** and a
   **Direct me** button.
5. At the shop they show the code. The provider types it on the desk; only then does the phone send the file, and it
   goes straight to the printer. The page must stay open on the phone until then.

Nothing of the document is kept: the box deletes its temporary copy as soon as the printer has it and clears the
print server's copy when the job is done. Only the order is recorded (pages, price, who was paid).

Without internet the map is a simple sketch with distances; with internet it is a street map. A phone only shares
GPS with secure pages, so **Use my GPS** goes through a small secure helper page (TapTap's, when the box is linked)
and comes straight back.

## Print near you: Wave, cash and your fee {#print-near-money}
<!-- pages: /printing/market/ /printing/market-settings/ · keys: wave payout provider paid when collected held refund cash hosting fee commission settle owe -->

- **Cash**: the provider takes it at the desk before pressing print.
- **Wave**: the customer pays into **your** Wave (the gateway under [[Money › Payment gateways]]) when ordering. Wave
  has no "hold", so the money waits in your account. When the print is collected, the provider's share becomes theirs:
  with a **Wave payout key** in the settings it is sent to their Wave number at once; without it the Print near you
  page lists what you owe each provider and you press **I paid them**.
- **Not collected or cancelled**: after the waiting time (12 hours unless you change it) the order ends and the Wave
  payment is given back. If Wave refuses, the page and an alert tell you to give it back by hand.
- **Printer problem** (paper, toner): the order is marked "could not print", nothing is charged, and the provider
  can press **Try again** with the same code.
- **Your hosting fee**: a percentage of each print, in the settings or per provider. On Wave prints it is kept back;
  on cash prints the page shows what each provider owes you.
