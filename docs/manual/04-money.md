---
title: Money
icon: bi-cash-stack
summary: Sales reports, resellers with wallets, and customers paying with mobile money on the login page.
pages: /billing/
---

Every code that is sold — at the counter, by a reseller, or bought online — is a **sale**. The box counts them by day,
plan, channel and reseller, and sends you a report every evening.

## Read your sales {#sales}
<!-- pages: /billing/sales/ · keys: sales revenue income report money today week month csv export channel plan reseller -->

[[Money › Sales]] shows the takings for the period you choose (**Show**), split by **day**, **plan**, **channel**
(cash / shop, reseller, mobile money on the portal) and **reseller**. **CSV** downloads every sale.

**Where the figures come from**: a box connected to TapTap shows TapTap's sales, and only those, for the routers it
serves. A box that is not connected shows its own. The label beside the title says which. Without internet the last
figures from TapTap stay, with their time. Your TapTap must be up to date for this; until then the page says so.

A batch counts as sold either when you tick *Record as a cash sale now* while making it, or code by code when each is
first used. Terminal: `ehs report` (today) or `ehs report --day 2026-12-01`.

## Get the daily report by email or Telegram {#daily-report}
<!-- pages: /system/settings/ · keys: daily report email telegram evening summary sales health -->

In [[System › Settings]] fill in the **report email**, and/or a **Telegram bot token and chat id**. Every evening the
box sends the day's sales, people online and its health.

## Resellers and agents {#resellers}
<!-- pages: /billing/resellers/ /billing/my/ · keys: reseller agent shop wallet top up discount credit limit commission sell vouchers -->

A reseller buys vouchers from you at a discount and sells them on. In [[Money › Resellers]]:

1. **Add** a reseller with a name, a **login** for their own page, a **discount %** and a **credit limit** (how far the
   wallet may go negative).
2. Top up their **Wallet** when they pay you.
3. **Issue & print** codes for them on their page — the wallet is charged the plan price minus their discount.

Resellers who sign in see only their own page, [[My reseller page|/billing/my/]]: their wallet, **Buy from wallet**,
and their batches to **Print**. You can also make a batch for a reseller from [[Hotspot business › Vouchers]].

## Customers pay with mobile money {#mobile-money}
<!-- pages: /billing/gateways/ /billing/payments/ · keys: mobile money wave modempay payment gateway online purchase buy portal api key webhook sandbox -->

1. In [[Money › Payment gateways]] **Add** a gateway: **Wave**, **ModemPay**, a **generic webhook** for another
   provider, or **Sandbox** to test (it approves every payment by itself).
2. Enter the keys your provider gave you (API key, secret, webhook secret, merchant id).
3. Make sure the provider's payment pages are in the [walled garden](help:walled-garden), so customers can pay
   before they log in.
4. *Buy with mobile money on the portal* must be on in [[Hotspot business › Hotspot settings]].

The customer picks a plan on the login page, pays on their phone, and is online seconds later with a fresh code. The
box **asks the provider** about every pending payment, so it works even without a public internet address.

## Follow and fix payments {#payments}
<!-- pages: /billing/payments/ · keys: payments pending failed paid mark paid customer paid but no code -->

[[Money › Payments]] lists every online payment: pending, paid, failed. If a customer shows you proof that they paid
and the provider never confirmed it, **Mark paid** gives them their code.
