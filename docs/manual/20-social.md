---
title: EHS Social & LBE wallets
icon: bi-diagram-3
summary: Join the box to EHS Social — a ledger shared by EasyHotSpot boxes like a blockchain — with anonymous, password-locked LBE wallets.
pages: /social/
---

EHS Social links EasyHotSpot boxes into one network that keeps a shared **ledger**. It works like a blockchain:
every box keeps a full copy, every entry is signed, and a copy changed on any box is rejected and replaced by the true
one. This first version carries **LBE** (low budget earnings) wallets. People are known only by a nickname the box
makes up for them.

## How the network works {#social-how}
<!-- pages: /social/ /social/network/ · keys: ledger blockchain block validator decentralized tamper anonymous lbe supply fee how it works -->

- **Blocks:** transactions are gathered into blocks. Each block carries the fingerprint (hash) of the block
  before it, and the box that made it signs it.
- **Validators:** the boxes admitted to the network take turns making blocks. If the box whose turn it is is
  offline, another steps in, and everyone follows the chain with the most weight. This is proof of authority, the
  way Ethereum's *Clique* works.
- **One fixed supply:** the network's creator sets the total amount of LBE once. All of it goes to the issuer wallet in
  block 0, and nothing can ever create more.
- **Fees:** every payment costs a small fee, which goes to the box that recorded it in a block. Admitting boxes and a
  wallet's first nickname are free.
- **Tamper-proof:** every hour each box re-checks every block, signature and balance. A block or balance changed on
  one box no longer matches, so that box drops the altered part and fetches the true chain again from the other boxes.
  [[EHS Social › Network & ledger]] shows the last repair, if any.

## Create the network (TapTap platform owner) {#social-create}
<!-- pages: /social/network/ · keys: create network genesis supply total fee decimals symbol issuer authority taptap owner -->

This is done once, on the box of whoever owns the network.

1. Turn on **EHS Social & LBE wallets** in [[System › Modules]].
2. Open [[EHS Social › Network & ledger]] and fill in **Create the network**:
   - the name and the symbol (LBE);
   - the **total supply**, the one big number;
   - the decimals;
   - the **fee per transaction**;
   - a strong password for the **issuer wallet**, which receives the whole supply;
   - this box's name and the address other boxes reach it at.
3. Note the issuer wallet's nickname. Open it on the [wallet page](/social/) to hand out LBE, for example to box
   owners who bought LBE with Wave or mobile money.

> **Warning:** The issuer wallet's password is the only key to the whole supply. Nobody can recover it. Back up its
> key from the wallet page (Receive › Back up my wallet key) and keep it offline.

## Join a box to the network {#social-join}
<!-- pages: /social/network/ · keys: join network peer url validator admit request approve remove sync nat -->

1. Turn the module on, open [[EHS Social › Network & ledger]], and under **Join a network** pick the network
   **Through TapTap** ([details](help:social-taptap)), or give the address of any box already on it.
2. The box copies the ledger from block 0 and checks every block and signature, then asks to become a validator.
3. On the network owner's box, the request appears under **Boxes asking to join**. Choose **Admit**. From the next
   block on, the new box takes its turn making blocks and earns the fees of the blocks it makes.

A box that other boxes cannot reach, for example one behind NAT, still takes part: it fetches blocks from the boxes it
can reach and sends its own out. Add more boxes under **Other boxes (peers)**. **Check now** runs the tamper check at
once.

## Through TapTap — boxes behind NAT {#social-taptap}
<!-- pages: /social/network/ · keys: taptap relay nat cgnat 4g no public address reach other boxes check in tunnel -->

Most boxes sit behind carrier NAT or a 4G router, so other boxes cannot call them. A box connected to TapTap
([[TapTap Network › Connect to TapTap]]) reaches the other boxes **through TapTap** instead. It needs no public address and no
open port, and nothing else has to be set up.

- **How it works:** every few seconds the box checks in with TapTap using its TapTap token.
  - It hands in the blocks TapTap does not have yet and the transactions signed on it.
  - It takes in the transactions signed on the other boxes.
  - When another box has a heavier chain, it downloads the missing blocks.
- **Safety:** TapTap checks every block's and transaction's hash and signature, so nothing can be altered on the way.
  Each box checks every block again itself, exactly as if it came straight from another box.
- **Joining:** under **Join a network › Through TapTap**, pick the network from the list (TapTap shows the networks
  whose boxes checked in during the last day), give this box a name and choose **Join**. The authority then admits it
  as usual.
- **The *Through TapTap* card** shows when the box last checked in and which boxes of the network TapTap saw in the
  last 10 minutes. Its switch turns the relay off, for example if this box only talks to boxes by address.

Boxes with addresses (**Other boxes by address**) keep working alongside. A box can use both.

## Wallets {#social-wallets}
<!-- pages: /social/ · keys: wallet nickname password anonymous send receive balance history qr backup key fee lbe -->

The [wallet page](/social/) is open to anyone who can reach the box, for example customers on the hotspot.
It is made for phones.

- **Make my wallet:** the box makes up a nickname such as *SwiftBaobab-4821*. There is no name, phone number or email.
  The wallet's key is encrypted with the owner's password, so the box itself cannot spend from it.
- **Send:** type the receiver's nickname (suggestions appear), the amount, an optional note (public on the ledger)
  and the password, which signs the payment. It shows as *waiting for the next block* until it is final.
- **Receive:** shows the nickname and a QR code. **Back up my wallet key** shows the key behind the wallet. Anyone
  who has it can spend the LBE.
- **Ledger:** the supply, the LBE in circulation, the fee, the boxes keeping the ledger, and every block and
  transaction.

> **Note:** Forgetting the password means losing the wallet; that is what makes it the owner's alone. Five wrong
> passwords lock the wallet for 15 minutes.

## What comes next {#social-next}
<!-- keys: roadmap voucher lbe convert cash out agents draws games groups posts blogs files smart contracts -->

Built on this ledger in the next versions:

- **Vouchers to LBE** at participating hotspots.
- **Buying LBE** with Wave or mobile money.
- **Cash-out through agents.**
- **Groups, posts, blogs and file sharing.**
- **Smart contracts** such as escrow, draws and games, with safeguards: a licence for paid games, 18+, daily limits,
  self-exclusion and provably fair results.
