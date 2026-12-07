# EasyHotSpot Print — print server

Turn it on under **System → Modules → Print server**, then press **Apply**. Apply starts CUPS and
Avahi, opens port 631 (IPP) and 5353 (printer discovery) for the networks allowed to print
(Print settings → *Who can print*; LAN and management by default, add `hotspot` for public printing)
and starts `ehs-printd`, the job loop. Turning the module off stops all of it at the next Apply. Your
data stays.

## How a job flows

1. A computer, phone or the web page sends the job to a queue on the box. Every queue **holds** jobs.
2. `ehs-printd` (every 2 s) counts the pages straight from the spool: PDF, PostScript, PWG / URF raster
   (what AirPrint, Mopria and the Windows IPP driver send) and text. Ghostscript measures the **ink on
   every page**. A page sent "in colour" that contains no colour is billed as black & white (*smart
   colour*). The cost is corrected for heavy pages too (photos cost more toner than memos).
3. The job is matched to its **computer → department / unit → office** and its **person**.
4. Policies run: *always black & white*, *always double-sided*, *double-sided from N pages* and a
   *largest job* limit.
5. Then it either prints straight away (**Direct**) or waits for a **PIN** (Secure release) or a
   **voucher** (Pay to print). It also waits when a quota or budget is reached, a prepaid balance is
   too low, or the computer is not approved yet.
6. On release, the money is taken (department chargeback, the person's balance or a voucher). A job
   that fails at the printer is refunded automatically.

**Nobody can skip step 5.** Every queue's device is wrapped by the `ehs` CUPS backend. The backend
refuses to send a job the box has not released. A client that asks CUPS for "no hold", or tries to
release its own job over IPP, still gets held. Release, move and option changes need the CUPS system
group, and only the box has it.

## Release modes

| Mode | Who it is for | How to print |
|---|---|---|
| Direct | Office printers | Prints at once; quota, budget and billing still apply |
| Secure release (PIN) | Confidential documents, shared printers | At the printer: scan the QR sticker or use the tablet, then type your personal PIN or the job code |
| Pay to print (voucher) | Library, cyber café, campus, hotspot | Type a print voucher at the printer or on *My prints* |
| Follow-me pool | Several printers | Print once to the pool, release at whichever member printer you walk to |

The PIN is shown in the document name ("PIN 48213 · Budget.pdf"), so people see it in their own print
queue window. People find their personal PIN on `http://<box>/print/` from their own computer, and the
installer prints it too.

## Installing printers

*Printing → Install printers*:

- **Windows 10 / 11**: `Install printers.cmd` (double-click) or `ehs-printers.ps1`. It uses the
  Microsoft IPP Class Driver, so no vendor drivers are needed. Silent deployment for GPO, Intune or
  PDQ:
  `ehs-printers.ps1 -Office "Head office" -Department "Finance" -Billing -Silent`
- **macOS**: `Install printers.command`
- **Linux**: `bash ehs-printers.sh` (needs CUPS), or `SILENT=1 BILLING=yes` for Ansible or SSH
- **iPhone / iPad**: AirPrint finds the printers on the same network. From another subnet, install
  the printer profile (`/print/install/ios.mobileconfig`).
- **Android**: Default Print Service (Android 8+) or the Mopria app.
- **Any phone or laptop, no setup**: upload a PDF or photo on `http://<box>/print/`.

Each installer asks for the **office**, the **department / unit**, the person, and whether prints from
the computer are **billed**. It then registers the computer with the box.

- The installers on the admin page carry the *installer key*. The computer is approved straight away
  and the billing choice is final.
- Self-service installers (`/print/install/`) can ask to be billed but cannot switch billing off.
  With *New computers need approval* on, their jobs wait until IT approves the computer.

## Billing rules (who pays)

1. Pay-to-print printer → voucher.
2. Anonymous web upload → voucher.
3. Person set to *Free* → nobody; set to *Prepaid* → their balance; set to *Department* → their department.
4. Billed computer → its department (chargeback), or the person's balance when the department is not billed.
5. Unregistered sender whose department is billed → the department.
6. Otherwise → not billed. The cost is still tracked.

Departments can have a **monthly budget** and a **page quota**; people can have a quota. Units roll up
into their department.

## Vouchers

*Printing → Print vouchers* generates batches. A voucher holds money credit or pages; a colour page
uses 3 page units by default. Print the cards as an A4 PDF with QR codes, mark a batch as sold (it
shows up in *Money → Sales*), or sell **print packs** online with the existing mobile-money gateways
at `http://<box>/print/`.

## Analytics & costing

*Analytics & costing* covers every period and every level: organisation, office, department, unit,
person, computer, printer, document, source and payer. It shows pages, colour, double-sided share,
real cost (paper + coverage-corrected toner), billed amount and margin. There is a weekday × hour
heat-map, CO₂ and trees, and findings such as "N sheets would have been saved by double-sided
printing" and "possible reprints". Every view exports to CSV, and *Every job* exports a full job log.
**Statements** give a monthly chargeback per department. They are snapshotted and e-mailed to the
manager on the 1st.

Printer health: status, toner and drum levels with colours come straight from the printers. A low
supply or a stopped or jammed printer raises an alert in Monitoring.

## Command line

```
ehs module list | on printing | off printing      # any module
ehs print status | printers | jobs | users
ehs print release 123 | cancel 123
```

## Testing without paper

```
ehs-sim printers --count 3 --port 8631     # virtual IPP Everywhere printers (toner runs low, jobs logged)
ehs-sim printstorm --box 10.0.0.1 --queue finance --users 40 --jobs 300   # many people printing at once
```

Point a printer at `ipp://<the PC>:8631/ipp/print` in *Printers → Add* (the Connect button finds it).

## Files

| What | Where |
|---|---|
| CUPS config (generated at Apply) | `/etc/cups/cupsd.conf` |
| Release guard backend | `/usr/lib/cups/backend/ehs` (0700 root) |
| Release tokens | `/var/spool/ehs-print/release/` |
| Web uploads | `/var/lib/easyhotspot/print-uploads/` (cleaned after 2 days) |
| Job loop | `ehs-printd.service` |
