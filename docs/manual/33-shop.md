---
title: "Shop: the till and the stock"
icon: bi-shop
summary: Sell at the till with a barcode scanner, know what is on the shelf, order in time, count, and see what the shop earns.
pages: /files/shop/ /files/shop/till/
---

The shop is part of the file server. Cashiers see only the till. Managers see everything.

## Start your shop {#shop}
<!-- pages: /files/shop/ · keys: shop store pos point of sale start first products today easy advice shopkeeper sold profit people cashier manager -->

1. [[File server › Shop & stock]] › **Settings**: the name on the receipt, how people pay, and under **People** who sells and who manages. They need an account on the file server.
2. **Shelves**: put your products in ([products](help:shop-products)).
3. [[File server › Shop till]]: open the drawer and sell ([the till](help:shop-till)).

**Today** shows what was sold, compared with last week at the same hour, who is at the tills, and what Easy thinks you should do first:
order something, take old goods off, or look at a price below its cost. *Have a look at these* lists sales with something odd, such as more
sold than the box counted.

Address, phone, TIN and VAT on the receipt come from Business ([settings](help:business-settings)). Prices have the VAT in them.

## The till {#shop-till}
<!-- pages: /files/shop/till/ · keys: till cash register sell scan barcode scanner camera basket pay cash wave qmoney afrimoney card change discount receipt print whatsapp offline drawer float customer screen park set aside split payment -->

**Open the drawer** first: count the money in it. Then:

- **Scan**, press a product, or type part of its name and **Enter**. `3*` before a code or name means three of them.
- Press a line to change its quantity or give a discount. A cashier can give a small discount alone. For more, a manager types their password once.
- **Pay** (or **F4**): choose how. For cash, type what the customer gives: the till shows the change, note by note. Two ways to pay on one receipt work too.
- **Print** the receipt, or send it by **WhatsApp**. The code on it opens the receipt on the customer's phone.
- **Set aside** keeps a basket while you serve the next customer.
- **Customer's screen** opens a second window for a monitor turned to the customer.

**When the network is away**, keep selling. The till says how many sales are waiting and sends them by itself when the box answers. Leave
the page open until then. Wi-Fi vouchers need the box.

**The drawer:** write down money you take out or put in. In the evening, **Count and close**: type what you count, and only then the box says
what should be there.

A USB or Bluetooth scanner works everywhere at once. Scanning with the phone's camera needs an https address and a browser that can read
barcodes, such as Chrome on Android.

## Products and shelves {#shop-products}
<!-- pages: /files/shop/products/ · keys: product price cost margin barcode label print photo category group supplier reorder expiry date excel import export csv stock broken lost move store room wifi voucher service -->

**Shelves** shows each product as a jar: the fuller, the more is there. Under it stands how many days it lasts at the speed it sells.

- **Product** adds one: name and price are enough. Scan an unknown code to start with it filled in. With the cost you see what you earn on each.
- **Excel** brings a whole list in, and gives an example file. Products that are here already get the new price and cost.
- Press a jar for its story: every sale, delivery and count. Write down there what was **broken or lost**, **used here**, or moved to another place.
- Choose several in the list view and **print labels** with barcodes. A product without one gets a code of your own.
- A **Wi-Fi voucher** product sells a hotspot plan: the code is made at the moment of the sale and stands on the receipt.

You never type a stock figure over. Correct it with a [count](help:shop-count), so you can always see why it changed.

## Orders and deliveries {#shop-orders}
<!-- pages: /files/shop/orders/ · keys: order purchase supplier delivery goods came in shopping list reorder whatsapp expense cost average -->

**Easy's shopping list** fills itself, from how fast things sell, how long the supplier needs, and the marks you set. Change the numbers and
press **Order these**. The order can go to the supplier by WhatsApp.

When the goods arrive: **It came**. Correct what really came and what it cost, add the best-before date, and put it on the shelf. **Goods
came in** is for a delivery you did not order here. The cost of a product is the average of what is there and what came. Tick **Paid now** to
put it in Business as an expense.

In the evening the box tells you what to order, with your other notifications. Switch that off in the shop's settings.

## Count the stock {#shop-count}
<!-- pages: /files/shop/count/ · keys: stocktake inventory count shelf difference shrinkage loss missing -->

**Start counting**, for everything or one group. Scan or press a product and type how many you see. Several people can count at once, and
the till goes on selling. **Finish** puts the shelves right and shows what was missing, and what it was worth. Products you did not count stay
as they are.

## Receipts and returns {#shop-sales}
<!-- pages: /files/shop/sales/ · keys: receipt return refund give back exchange drawer difference find sale -->

Find a receipt by its number, product, customer or cashier. **Something comes back** gives money back, never more than was paid. Untick **Back
on the shelf** for something broken. Beside it stand the drawers that were closed, and whether the money was right.

## Pay later {#shop-tabs}
<!-- pages: /files/shop/tabs/ · keys: credit debt owe book pay later customer tab remind -->

At the till choose the customer, then **Pay later**. **Who owes** lists what is open. **They pay** takes all or a part, and **Remind** writes a
friendly WhatsApp message for you to send.

## The money of the shop {#shop-money}
<!-- pages: /files/shop/money/ · keys: report profit sales best seller hour cashier week month year excel vat -->

What was sold and earned, for any days: what earns the most, when people come, how they pay and who sold. **Excel** gives every line for the
accountant. The shop's money is in the [Business overview](help:business-home) too. Wi-Fi vouchers sold here are counted with your Wi-Fi sales.

## The shop's settings {#shop-settings}
<!-- pages: /files/shop/settings/ · keys: shop settings places store room branch till methods payment paper 58 80 discount oversell groups colours people -->

- **People:** *Sells* opens the till. *Manages* opens everything. Only an administrator changes this.
- **Places:** a second shop with its own till, or a store room. Each has its own stock.
- **Sell what the box thinks is gone:** on, a sale is never stopped by a wrong count. You see it on Today. Off, the till refuses it.
