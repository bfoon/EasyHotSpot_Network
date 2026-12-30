---
title: Business: payroll, invoices and expenses
icon: bi-briefcase
summary: Pay your staff with payslips they can show anyone, bill customers with invoices, quotes and receipts, keep every expense with its receipt, and see the money of the month — on the file server.
pages: /files/business/ /files/business/me/
---

Business keeps the paperwork of a small business on the box: the staff and their pay, payslips, invoices, quotes,
receipts and expenses. Every document it issues is a PDF kept in Files, with a **QR code** anyone can scan to check it
is genuine, and its fingerprint sealed in EasySign's ledger ([the ledger](help:easysign-ledger)). It can email
payslips and invoices with the box's own email ([email](help:email)) — only when you press send.

Who may use it: administrators, and the people an administrator ticks in **Settings › Who uses Business**
([settings](help:business-settings)). Everyone else with a file server account sees only **My payslips**.

## The overview: the money of the month {#business-home}
<!-- pages: /files/business/ · keys: business overview money in out profit dashboard owe outstanding overdue month chart wifi sales -->

[[File server › Business]] opens with this month: **money in** (Wi-Fi sales of the box and invoices paid), **money out**
(expenses and the cost of approved payroll, the employer's pension included), what is **left over**, and what
customers **owe you** — with the overdue part. The chart shows the last 12 months; hover a month for its parts, or
open **See it as a table**.

What the [shop](help:shop) took is in the money in too.

Beside it: the next pay run to finish, what was spent by category this month, and the latest invoices and expenses.
The buttons at the top make an invoice, a quote or an expense straight away.

> **Tip:** Put your business name, address and TIN in **Settings** first: they go on every document.

## Staff {#business-staff}
<!-- pages: /files/business/staff/ · keys: staff employee worker salary basic allowance transport housing deduction bank account mobile money wave tin sshfc number add staff -->

[[File server › Business]] › **Staff** › **Add a staff member**: their name and **basic salary** are enough to start.
Then, when you have them:

- **Allowances** paid every month (transport, housing, responsibility…). Tick **not taxed** only for an allowance GRA
  does not tax.
- **Other deductions** taken every month (union dues, a savings scheme).
- **Paid by**: bank transfer (bank and account number), mobile money (the number) or cash. It goes on the payslip and
  on the bank list.
- **TIN** and **SSHFC number**, and whether they pay PAYE and are in the pension scheme.
- **Their email**, to send them their payslips.
- **Their box account**: then they read their own payslips in **My payslips** ([My payslips](help:business-me)).
- **Their Sense person**: the pay run then shows how many days Sense saw them at work ([attendance](help:iot-attendance)).

**Loans and advances** (on the staff member's page): the amount and what comes back each month, from a month you
choose. Each approved payslip takes the repayment — never more than what is left of the pay — and the page shows what
is left to pay back. **Stop the repayments** ends one early.

When someone leaves, put the date they left: they stay in the list (under **Everyone**) with their payslips, and are no
longer put in new pay runs.

## Payroll: a month's pay in four steps {#business-payroll}
<!-- pages: /files/business/payroll/ · keys: payroll pay run salary month approve payslip paye gra sshfc pension overtime unpaid leave bonus net gross reopen paid bank list schedule register -->

[[File server › Business]] › **Payroll** › pick the month › **Work it out**. Everyone working that month is put in, with
their pay worked out:

1. **Check.** For each person type the **unpaid days**, **overtime hours** and a **bonus** — the line and the totals
   add up as you type (Enter goes to the next person). **⋯** adds one-off lines (a night-shift payment, a damaged
   phone to take off) and a note printed on the payslip. A warning shows under a name when something needs a look
   (no bank account, pay below zero…). Change a staff record or a rule and the draft is worked out again.
2. **Approve and issue the payslips.** Each payslip becomes a PDF in **Files › Business › Payroll › (month)**, with
   its QR code, sealed in the ledger; loan repayments are taken. Staff linked to an account get a notification and see
   it in **My payslips**. An approved run never changes; **Reopen** it (with a reason) to correct it: the payslips
   issued are marked *withdrawn* on their check page, loans are given back, and you approve again.
3. **Pay.** Download the **bank and mobile money list** for the bank or a bulk payment, the **PAYE schedule** for
   GRA, the **SSHFC schedule**, or the full **payroll register** (Excel, or open it in **Sheets** to work on it).
   Then **Mark as paid**.
4. **Send.** **Email everyone their payslip** ([emailing](help:business-email-slips)) — or one person with the send
   button on their line.

**How the pay is worked out:**

- **Gross** = basic + allowances + overtime + bonus + one-off pay − unpaid days. An unpaid day is basic ÷ the month's
  working days; an overtime hour is basic ÷ working days ÷ hours a day × the overtime rate (1.5 to start).
- **PAYE** uses the yearly bands: the month's taxable pay × 12 goes through the bands, and the tax is divided by 12.
  The bands to start are The Gambia's from January 2025 — 0% up to GMD 36,000 a year, then 5%, 10%, 15% and 20% for
  each next GMD 10,000, and 25% above GMD 76,000. **Check them with GRA when a budget changes them** and update
  them in Settings ([settings](help:business-settings)).
- **SSHFC** (the National Provident Fund): 5% of basic from the staff member, 10% from you (it shows on the payslip,
  and in the cost to you).
- Then the other deductions, one-off deductions and loan repayments. **Net** is what they get.

An **extra run** for the same month (a bonus, a correction) needs a name, like “December bonus”; it takes no loan
repayments.

## Emailing payslips {#business-email-slips}
<!-- pages: /files/business/payroll/ · keys: email payslip send staff mail locked password pdf attachment message subject -->

Once a run is approved, **Email everyone their payslip** sends each person their PDF at the email on their staff record,
with the box's email ([set it up](help:email)). Nothing is sent before you press it. Each line shows whether it went
(a green envelope), or why not (a red one — point at it for the reason). Press the send button on one line to send that
one again.

In **Settings › Emailing payslips** you write the subject and the message; `{first_name}`, `{name}`, `{period}`,
`{net}` and `{business}` are filled in for each person. **Lock emailed payslips** puts a password on the PDF: the
staff member's number (S001…), so a payslip sent to a shared or wrong address is not read by anyone.

## My payslips {#business-me}
<!-- pages: /files/business/me/ · keys: my payslips my pay salary slip download staff self service net pay year -->

[[File server › My payslips]] shows your own payslips once payroll links your staff record to your box account: the
month, gross, PAYE and net, with the PDF to open, download or print. Each new payslip also appears in **Files ›
Shared with me**, and you get a notification.

The QR code on a payslip opens its check page: give it to a bank or a landlord, and they see it is genuine and
unchanged ([checking](help:business-check)).

## Invoices, quotes and receipts {#business-invoices}
<!-- pages: /files/business/invoices/ /files/business/quotes/ · keys: invoice quote quotation estimate receipt bill customer vat discount due date paid partly overdue void copy email number inv -->

[[File server › Business]] › **Invoices** (or **Quotes**) › **New**:

1. **Who it is for**: pick a customer, or type a new name (tick **Keep them as a customer**), with their address,
   email and phone.
2. **The lines**: what you sold or did, the quantity and the price; Enter in a price starts the next line. Untick
   **VAT** on a line that carries none. A **discount** comes off before VAT. The total adds up as you type, and the
   draft saves by itself.
3. **Issue it**: it gets its number (INV-0001…, or QT-0001… for a quote), a PDF in **Files › Business › Invoices**
   (or Quotes) with **how to pay you**, your terms and a QR code, and it is sealed. **Issue and email it** sends it at
   the same time.

An issued invoice never changes. Its page shows the PDF, what is still to pay, and:

- **Record a payment** (cash, Wave, QMoney, Afrimoney, bank, cheque, card): each one makes a **receipt** (RC-0001…)
  kept in **Files › Business › Receipts**. Pay in parts if they do; the invoice says *part paid*, then *paid*.
- **Email it**, **Copy** it (a new draft from it), **Sign** it with EasySign, or **Void** it with a reason (only
  before any payment; the check page then says it is void).
- A quote: **Make it an invoice** when they say yes, or mark it **Accepted** or **Declined**.

The lists show what is to be paid, what is **overdue** (past its due date, in red) and the drafts.

## Customers {#business-customers}
<!-- pages: /files/business/customers/ · keys: customer client account statement balance owe billed contact -->

[[File server › Business]] › **Customers**: who you bill, what they were billed and what they still owe. A customer's
page lists their invoices and quotes, makes a new one for them, and gives their **statement**: every invoice and
payment with the running balance, to send them or keep.

## Expenses {#business-expenses}
<!-- pages: /files/business/expenses/ · keys: expense spend cost receipt photo fuel nawec gamtel rent category petty cash vat export -->

[[File server › Business]] › **Expenses**: the amount, the date, a category (fuel, electricity, rent… — your own
list in Settings), who was paid, how, and the **receipt**: a photo taken with the phone or a PDF. The receipt is kept
in **Files › Business › Expenses › (month)**. When a staff member paid out of their pocket, pick them: it shows on the
line, so you remember to pay them back.

Each month shows the total, the share of each category (click one to see only it), the VAT in them, and an **Excel**
or **CSV** export for the accountant.

## Checking a document: the QR code {#business-check}
<!-- pages: /files/business/ · keys: check verify genuine fake qr code payslip invoice receipt bank landlord authentic withdrawn void -->

Every payslip, invoice, quote and receipt carries a QR code and a short code. Scanning it opens a page on the box that
anyone can see, without an account:

- **Issued by (your business)**, with what it is, for whom, the period or date and the amount — or **no longer
  valid**, with the reason, when it was withdrawn or voided. An invoice also shows whether it is paid.
- **Is your copy the very one issued?** Drop the PDF there: its fingerprint is compared with the one recorded when it
  was issued. Change one figure and it says so. The file is not kept.
- The ledger record that seals it.

Invoices, quotes and receipts can be downloaded from their check page by the customer; payslips cannot (the
staff member has theirs).

> **Tip:** For the QR code to open from outside your network, the box needs an address people can reach — the
> same as for [shared links](help:files-share).

## Business settings {#business-settings}
<!-- pages: /files/business/settings/ · keys: business settings company name tin vat number prefix numbering due days payment details terms paye bands tax sshfc pension overtime pay day who uses business payroll manager books access -->

[[File server › Business]] › **Settings**:

- **Your business**: name, address, phone, email, TIN, VAT number and a colour, for every document (the logo is the
  one in [System › Settings](help:settings)).
- **Invoices, quotes and receipts**: VAT on or off and its rate (15% in The Gambia), how numbers start (INV-, QT-, RC-
  and the next number), the days to pay and how long a quote holds, **how to pay you** (Wave, QMoney, bank account),
  terms, a footer, and your expense categories.
- **Payroll rules**: the PAYE bands (with **The Gambia 2025** to put them back), the pension scheme's name and parts,
  whether it is taken before tax, hours a day, the overtime rate, the pay day and a line for every payslip. Draft pay
  runs follow a change at once; approved ones never change.
- **Emailing payslips**: the subject, the message and the lock ([emailing](help:business-email-slips)).
- **Who uses Business** (administrators only): tick who handles **Payroll** (staff, pay and payslips — they also see
  the books) and who handles the **Books** (invoices, quotes, customers, expenses). They get the **Business** folders
  in Files to read; the documents stay in the files of the first person who used Business. Every change is in the
  audit log.
