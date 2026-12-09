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
