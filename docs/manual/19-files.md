---
title: File server & chat
icon: bi-folder2-open
summary: Your own private file server on the box — folders, extra disks and network drives, encryption, sharing, storage charts, chat, phone backup and EasySign for signing documents.
pages: /files/ /files/sign/ /files/tools/ /files/qr/ /files/vouchers/ /pocket/
---

The file server turns the box into the place where your organisation keeps its files. People open them in the web
portal on the office network, or in the **EasyHotSpot app** from anywhere through its private tunnel. Files stay on
your own disks, encrypted. Nothing goes to a cloud.

Documents, spreadsheets, slides, the PDF tools, plans and forms are in the [Office chapter](help:office-home).

## Rooms: switch parts of the file server on or off {#files-rooms}
<!-- pages: /files/rooms/ · keys: rooms parts sub modules submodule switch turn on off hide chat office studio planner forms business shop vouchers pdf qr easysign admins only disable workflows flows -->

[[File server › File server rooms]] shows each part of the file server as a window in a house. Only administrators can open it.

- Press a window to switch that part **off** or **on**. It works at once, for everybody.
- **Admins only** keeps it open for administrators, for example to try it first.

A part that is off is gone from the menu, its pages do not open, and links to it for people outside stop. Nothing is deleted: switch it on
again and all of it is there. Studio needs Office, and Workflows need Forms. Files, drives and people have no switch. To switch the whole file server off, use
[Modules](help:modules).

## Turn the file server on {#files-on}
<!-- pages: /system/modules/ /files/ · keys: file server enable turn on module files chat storage nas share drive -->

1. Open [[System › Modules]] and switch on **File server & chat**. A new group, *File server*, appears in the sidebar.
2. Open [[File server › Files]]. Your own **My files** is ready. Administrators can use the file server straight away.
3. Add the people who will use it: [[File server › People & teams]].

The files are kept in the box's data folder until you add a drive. See [add a disk or a network drive](help:files-drives).

Terminal: `ehs module on files`.

## Files: folders, uploads, versions {#files-explorer}
<!-- pages: /files/ · keys: files folders upload download drag drop new folder rename move copy delete bin trash restore version star search zip preview open view pdf word excel powerpoint docx xlsx pptx csv markdown -->

[[File server › Files]] works like the file manager on your computer:

- **Upload:** drag files, or [whole folders](help:files-folders-in), from your computer onto the page or onto a folder, or press
  **Upload files** or **Upload a folder**. Any size works. A dropped connection carries on where it stopped, so a 5 GB video
  never starts again.
- **Select** with the round tick, Ctrl-click or Shift-click, or press Ctrl+A. You can then download the selection
  (as one .zip), share it, move it, copy it, send it in chat or delete it. Drag files onto a folder or onto the path
  at the top to move them.
- **Open** a file to view it. Photos show at once and **View original** loads the full-quality file. Videos and
  music stream and can be skipped through.
- **PDFs** open in the box's own reader, in every browser and on phones: turn pages, zoom (or Ctrl + mouse wheel,
  or pinch), fit the width or the whole page, and open it in a new tab to print. A PDF signed with EasySign shows its
  seal on top: **signed and not changed since**, **the unsigned original** (with the way to the signed copy),
  **added to after signing** or **changed after signing**. A PDF signed somewhere else says so, with a link to check
  it on TapTap.
- **Word, Excel, PowerPoint and OpenDocument** files show what they say: a document as a page, a spreadsheet with its
  sheets, a presentation slide by slide. **CSV** opens as a table, **Markdown** as a formatted page, **text and code**
  with line numbers, and **zip and tar** archives as a list of what is inside. Nothing in a file is run: only its
  words and numbers are shown. A video or photo the browser cannot play (MKV, HEIC…) says so and offers the
  download.
- **More kinds open too:** emails (.eml), contacts, calendars, SQLite databases, e-books, fonts, 3D models (turn them
  with the mouse), and routes and places on a map (GPX, KML, GeoJSON). For everything else you see the first bytes and
  what the file seems to be. Photos: scroll or pinch to come closer, drag to move, and turn them with the round arrow.
- **Details** (right-click, or ⋮ in the list) shows who uploaded the file, when it was taken, the camera and the
  place for photos, and its **versions**. Uploading a file again as a **New version** keeps the earlier ones (10 by
  default), and you can restore any of them.
- **Deleted** files go to the **Bin** for 30 days. Restore them from there.
- **Search** (press /) looks through the names and notes of every file you can open.

> **Tip:** A file that is the same as one already on the drive is stored only once, so copying, saving from chat
> or uploading the same photo twice uses no more space. [[File server › Storage insights]] shows how much this saves.

## Upload a whole folder {#files-folders-in}
<!-- pages: /files/ · keys: upload folder folders subfolder sub folder directory drag drop whole structure empty resume again sync compare new changed beside pause stop take back visitor link -->

Press **Upload a folder**, or drag one or more folders onto the page. All the folders inside come along, also empty ones (when
you drag them; the button of most browsers leaves empty ones out).

**First you see what is in it:** how many files, which kinds, and how large each folder is. Take away the tick of what should stay
at home. Hidden files of the computer (`.DS_Store`, `Thumbs.db`) and what programs make again by themselves (`node_modules`…) stay
out unless you tick them. The sheet also says when there is not enough room.

**Then the folder fills up**, at the bottom right. **Pause** it, **Stop** it, or press **Inside** to see each folder. Keep the page open until
it is green. Small files travel in packs, so thousands of them go much faster than one by one.

- **A folder of that name is here already?** **Fill up the one that is here** sends only what is new or changed; a changed file becomes a
  new version, and nothing is deleted. **Put it beside** makes a second folder.
- **The line broke, or you closed the page?** Files shows that the folder did not arrive completely. Choose the same folder again,
  and only the rest is sent.
- **Some files did not come?** They are listed with the reason. **Try again** sends those only.
- **The wrong folder?** **Take back** moves a folder you just brought in to the Bin.
- **From somebody else:** a share link of a folder that accepts files also takes whole folders. Each arrives as a folder of its own, with
  the name of the sender in front.

> **Note:** Phones show **Upload a folder** only when their browser can do it.

## Easy in every file {#easy-files}
<!-- keys: easy ai beside open file ask question explain summary excel word powerpoint ppt pdf code picture image change correct spelling clean translate chart totals suggestions track changes copy take back undo speaker notes form fill compare two files voice -->

Open a file and press **Easy** at the top. He sits beside it, on Excel, Word, PowerPoint, PDF, text, code, pictures,
archives, and in Docs, Sheets, Slides and the PDF tools. Close him with the ✕. He comes along to the next file only
while you keep him open, so he is there when you want him.

**At a glance.** Before you ask, you see what is in the file and what stands out: numbers stored as text, double rows,
places still to fill in, slides with too much text, a scan without text, the place hidden in a photo. This is counted on
the box, without AI, and works also when no AI is set up.

**Ask.** "What do I have to do, and until when?" The answer shows where it stands: press **P3**, **Sales!D2** or
**page 4** and the place lights up in the file. Sums are worked out by the box, not guessed by the AI. Mark words or
cells first to ask only about them: in the editors Easy then [sits down beside them](help:office-highlight). **A second file** compares two.

**Let him work.** "Correct the spelling", "clean this list and make totals with a chart", "write speaker notes",
"translate it into French", "fill in this form". You see every change before and after, untick what you do not want, and
press **Change the file**. Nothing is saved before that.

- The old version stays: **Take it back** brings it back at once, and all versions are under the file's details.
- What you did not ask for stays as it is: looks, pictures, charts, macros.
- In Word files, **as suggestions** writes the changes as suggestions that can be accepted or refused in Word.
- In Excel, the results of formulas are worked out too. What the box cannot work out, Excel does when it opens the file.
- A PDF is like paper: he fills in forms, marks words, turns and removes pages in a **new file**. To rewrite one, ask
  for a Word document made from it.
- **New files**: "make slides from it", "an Excel table of these prices", "a one-page summary as Word".

**Who sees what.** The same rights as everywhere: who may only look at a file gets the changes in a copy. Your talk about
a file is seen by you only, kept sealed, and goes away 90 days after the last question, or at once with the bin at the
top. Visitors of a share link do not get Easy.

**Where he thinks.** With the box's own model nothing leaves the box. An outside service reads files only when an
administrator has allowed it in [[AI assistant › AI settings]]. If both are there, you choose under the question. To
look at pictures and scans, the model has to be able to see.

He does not change protected or signed files, files with a password, or files over 25 MB, and he cannot hear or watch
recordings and films.

## Share with people and by link {#files-share}
<!-- pages: /files/ /files/links/ · keys: share people link password expire download limit file request upload permissions view edit manage team folder -->

- **With people:** choose **Share** on a file or folder and add people. **Can view** lets them open and download,
  **Can edit** also lets them add, rename and delete, and **Can manage** also lets them share it further. It
  appears in their **Shared with me** and in their phone app.
- **By link:** anyone with the link can open it, no account needed. See [links with limits](help:files-links).
- **File request:** on a folder link, tick **Visitors may add files**. A client or a partner then sends you files
  through the link without an account, each one marked with their name.
- **Team folders** belong to a team, not to one person. Administrators make them in [[File server › People & teams]],
  choose who is in them, and can keep them on a particular drive.

Each person's **My files** is private: administrators do not see it either, unless *Administrators may open
everyone's files* is switched on in [[File server › File server settings]]. Share links are listed under **Share
links** in Files. Stop one there at any time.

## Share links with limits, and who opened them {#files-links}
<!-- pages: /files/links/ · keys: share link expire time limit hour date device one device lock view only download edit change password email qr who opened ip address computer name browser block watermark network -->

Choose **Share** on a file or folder, then **New link**:

- **Look, Download or Change.** *Look* shows it on the page without a download button. *Change* lets the visitor edit
  documents, spreadsheets, presentations, designs and text files on the page, or send a new version of any file. Every
  change is a version, marked "by link", that you can take back under **Details › Versions**.
- **Works for** an hour, a day, 30 days, or until a date and time you choose.
- **Devices.** *Only the first device that opens it* ties the link to one phone or computer. The visitor presses **Open
  here**, and from then on nobody else can use it. You can also allow a number of devices.
- **Password**, and under **More limits**: how often it may be opened or downloaded, from which addresses or only from
  *this network*, words for the visitor, a watermark with the visitor's address and the time, and an email to you when a
  new device opens it.

On the link you made:

- **Email** sends it. Everyone gets a link of their own with the same limits, so you see who opened it and can stop one
  without the others. Email has to be set up in [[System › Email]].
- **Who opened it** lists every device: browser, system, screen, time zone, IP address, how often and what was done. For
  devices on your own network you also see the computer name and the network card. From the ⋮ menu you can allow only
  that device from now on, free its place, name it or block it.
- **Change** gives the same link other limits, also a longer or shorter time. **QR** shows it as a code.

Visitors read on the page that you can see this. WhatsApp and other messengers fetch a preview of a link; that takes no
device place and counts as no opening.

> **Good to know:** A device is known by a cookie. Another browser on the same phone, a private window, or cleared
> browser data count as a new device. And nothing can stop someone from photographing the screen.

**Links for people outside:** a link carries the address you use yourself, such as 192.168.1.10, which only works on your
network. Put the address people outside use into [[File server › File server settings]] › *Address people outside use*.

## QR codes only {#qr-codes}
<!-- pages: /files/qr/ · keys: qr code barcode link wifi contact excel spreadsheet many bulk logo print sheet svg png -->

[[File server › QR codes]] makes plain QR codes, without a voucher or a design around them.

**One code**: choose what it holds (a link, text, Wi-Fi, WhatsApp, a phone call, an email, a contact card or a place) and fill in the form. Change the dots and colours, put a logo in the middle or words under it. Save it as **PNG**, **SVG** or **PDF**, or **Copy** it.

**Many codes from Excel**:

1. Drop your Excel file (or a CSV) on the page. One code is made for every row.
2. Choose the column that goes **into the code** and the one **written under it**. *My own text with columns* builds a link from several columns, for example `https://example.com/?id={{Number}}`.
3. Take them as **print sheets** (PDF, in the size you choose), a **ZIP** of pictures, or your **Excel file with the codes inside**, one beside each row.

The codes are drawn in your browser. Nothing is sent to the internet.

## File vouchers: fuel, discounts, shows and more {#file-vouchers}
<!-- pages: /files/vouchers/ /files/vouchers/campaigns/ /files/vouchers/new/ /files/vouchers/c/ · keys: file voucher fuel discount promo show event ticket gift card meal transport loyalty stamps coupon print excel shared code -->

[[File server › File vouchers]] makes vouchers for anything but the Wi-Fi. They have their own dashboard, apart from the hotspot's vouchers and sales.

1. Press **New vouchers** and choose what they are for: fuel, a discount, a promo, a show, a gift card, meals, transport, loyalty stamps, a service or your own idea. The card on the right shows the result.
2. Fill in what the voucher gives, its price, how long it works and which partners accept it. Press **Continue**.
3. Make the vouchers: **a number of them**, **from Excel** (one per row; columns *Name, Phone, Email, Code, Value, Seat, Price, Paid*), or **one code for everyone** for posters, with a limit.
4. **Print sheets with cutting marks**, take one picture each, or open a single voucher to print or send it by WhatsApp.

| Kind of voucher | What happens at a scan |
|---|---|
| Money, litres, meals, rides | The partner types how much is taken. The rest stays on the voucher. |
| Discount | The partner types the bill. The app says what is taken off and what the customer pays. |
| Entry or item | One scan, one use. A ticket for a family can let in several people at once. |
| Loyalty | A stamp at each visit. The last one gives the reward. |

**Not paid yet**: the partner's app asks for the price first and records how it was paid.

What a voucher does cannot change once vouchers exist. **Stop** a campaign to pause all its vouchers, or tick single vouchers and **Cancel** them. The dashboard shows each scan seconds after it happens.

## Partners and their app {#voucher-partners}
<!-- pages: /files/vouchers/partners/ · keys: partner app apk android iphone scanner phone setup code relay taptap settle owe balance logo colour install -->

A partner is a place that accepts your vouchers. Administrators find them under [[File server › File vouchers]] › **Partners and app**.

1. **Add a partner**, with a colour and logo.
2. Press **Make the app for …**. The box builds an Android app with the partner's name, colours and connection inside.
3. Send them the app or its download link. They install it, type a name for the phone and press **Start**.

iPhones and computers use the **web version** link. A setup code works for the number of phones and days you chose, then ends.

**From anywhere**: before you make the app, switch on **Reach the box from anywhere**. Scans then travel through the TapTap relay this box uses for web apps, under the same subscription. No port is opened. On the office network the app talks to the box directly. The web version needs https to use a camera outside the office: it works there when your TapTap has its own domain for web apps. The Android app does not need that.

**The app cannot connect**: open the partner on the box. It tests the way through TapTap and says what is wrong. In the
app, **This phone** shows each address it knows and whether it works. Then make a new app and install it over the old
one: the phone keeps its name and learns the new addresses. Or press **Use a new setup code** in the app and scan the code
on the partner's page. An app made before you switched on *Reach the box from anywhere* only works in the office.

**No connection for a moment**: the app says so and books nothing. When an answer is lost on the way, the same scan can be sent again and counts once.

**A lost phone**: open the partner and press **Disconnect** beside it.

**Settle up**: the box adds up what you owe each partner for what vouchers gave, minus the money they collected for you. **Write it down** when you pay. This only keeps the account; it moves no money.

## Scan on the box itself {#voucher-scan-here}
<!-- pages: /files/vouchers/scan/ · keys: scan voucher camera take back undo mistake -->

[[File server › File vouchers]] › **Scan here** does the same as the partner app, for this box or in a partner's name. The camera opens on https or on the box itself; elsewhere take a photo of the code or type it.

A mistake: a partner may **Take back** a scan within ten minutes. On the box, open the vouchers and press **Take back the latest scan** at any time.

## File tools: zip, pictures, names, clean-up {#files-tools}
<!-- pages: /files/tools/ · keys: tools zip unzip archive password extract tar compress pictures resize convert jpg png webp exif gps watermark rename many sort folders duplicates clean compare diff split join parts fingerprint checksum sha256 md5 text edit note -->

[[File server › File tools]] has them all. In Files, choose files or folders and press **Tools**.

- **Make a zip** from any files and folders, at any level, with everything inside. It is kept as a file next to them.
  With a password it is locked with AES-256 (the names of the files stay readable). Nobody can open it without the
  password, the box neither.
- **Open an archive** (.zip, .tar, .tar.gz, .tar.bz2, .tar.xz): walk through its folders, look at a file inside, open a zip
  in a zip, take out only what you tick, or unpack all of it. In a .zip you can also add files and take files away. The
  zip as it was stays under Versions. The box does not open .rar and .7z.
- **Picture tools:** smaller, another format, turned, black and white, with words on them, for many pictures at once. The
  hidden details (place, camera, date) can be taken out.
- **Rename many** with numbers, dates and find-and-replace. You see the new names first.
- **Sort into folders** by month, year, kind, ending or first letter.
- **Clean up** shows files you have more than once, empty folders, the largest files and those not changed for a year.
  What you tick goes to the Bin.
- **Compare two files** line by line: text, Word, Excel, PDF.
- **Cut into parts** and **put parts together** (7-Zip can join them too).
- **Fingerprint:** check that a file is the right one, unchanged.
- **Text files:** *New › Text file*, or **Edit text** on a file.

Long work goes on in the background. The card in the corner shows how far it is, and its ✕ stops it.

## Add a disk or a network drive {#files-drives}
<!-- pages: /files/drives/ · keys: drive disk usb hdd ssd nas smb cifs windows share nfs mount format erase add storage space capacity default spill encrypted read only move evacuate smart health -->

[[File server › Drives]] shows every drive: how full it is, what part the file server uses, its health (temperature,
age and wear of a real disk), and **in how many days it will be full** at the current pace. To add space:

- **A disk:** plug a USB or internal disk into the box and choose **A disk**. The box lists the disks it sees.
  Choose **Use it as it is** to keep what is on it, or **Erase and prepare it** to format it (you type its size to
  confirm). The disk the box runs from is never offered.
- **A NAS or Windows share** (SMB) or **an NFS share:** give its address and login. The password is kept readable
  by the system only.
- **A folder on the box:** another place on the box's own disks.

New files go to the drive of their folder, then the person's drive, then the **default** drive. When a drive is 92%
full, new files go to the drive with the most room. To retire a drive, use **Move files away**, then **Remove**.

> **Note:** Disks are mounted with `nofail`. A disk that is missing at start-up never stops the box from starting,
> and the box never writes into an empty mount point. You get an alert when a drive stops answering.

## Encryption and security {#files-security}
<!-- pages: /files/drives/ /files/settings/ · keys: encryption encrypted aes security private safe stolen disk keys tunnel permissions audit secure -->

- **Encrypted at rest:** with encryption on (the default for every drive), each file is stored with AES-256-GCM
  under its own key. A stolen disk or a copied NAS share shows only unreadable data, and a damaged or altered file
  is refused instead of being opened.
- **Names never touch the disk:** files are stored under random ids, so no file name can reach outside the file
  server.
- **The phone app** reaches the box only through its own WireGuard tunnel. Its key works from that phone only.
- **Chat messages** are encrypted on the box too.
- Uploaded web pages and pictures that contain code are always downloaded, never shown inside the portal.

## Storage insights {#files-insights}
<!-- pages: /files/insights/ · keys: storage insights charts graphs space usage who uses largest files growth forecast uploads downloads activity -->

[[File server › Storage insights]] shows, for the whole server or just your files:

- **What takes the space:** photos, videos, documents, audio, archives.
- **Uploads and downloads per day**, and **how files arrive** (web portal, phone app, phone backup, links).
- **Drive growth** and the **forecast**: when each drive will be full at the current pace.
- **Who uses the space**, the **largest files**, and the latest activity.

People who are not administrators see their own numbers and their allowance.

## People, allowances and phones {#files-people}
<!-- pages: /files/people/ · keys: people users members accounts quota allowance space limit pair phone qr chat permission backup password team -->

In [[File server › People & teams]]:

- **Add a person** with a new account (they then see only Files, Chat and the manual) or give someone who already has
  an account access.
- **⋯ › Settings & space:** their space allowance, which drive keeps their files, and whether they may chat, make
  share links or back up their phone.
- **⋯ › Pair their phone:** shows the QR code they scan in the EasyHotSpot app. The phone then opens straight into
  their files, chat and backup. It needs **Phone app & secure tunnel** to be on.

## Chat {#files-chat}
<!-- pages: /files/chat/ · keys: chat message messages group whatsapp send photo video file reply react reaction read receipt typing delete edit sound notification ding bell mute -->

[[File server › Chat]] is a private messenger between the people who use the file server, on the web and in the app:

- **Photos and videos go as the originals.** They are not shrunk, the EXIF data is kept, and any size works.
- **Files already on the server are sent instantly** (Attach › From my files). Nothing is uploaded and no extra space is used.
- **Save to my files** keeps an attachment in your folders in one click.
- **Replies, reactions, editing (24 h), delete for everyone, read receipts (✓✓), "typing…"**, groups with admins, a
  photo and document drawer per chat, and search.
- Paste a screenshot or drop files onto a chat to send them.

**A sound for every new message.** On the web it chimes on whichever page of the box you are on — Files, Chat or any
other — with a note at the corner (click it to open the chat) and a count on **Chat** in the menu; in the chat you are
reading, a softer note. A browser only makes sound once you have clicked or typed on the page. When the tab is in the
background you also get the computer's notification, if you allowed notifications. In the app the phone plays its own
notification sound (and vibrates), wherever you are in the app; with the app in the background you get a notification.
A phone on silent stays silent, and on vibrate only vibrates.

- The **bell** at the top of the chat list switches the sound off or on (for this browser, or this phone).
- A chat you **muted** never makes a sound, and your own messages don't either.
- When Android has closed the app completely, new messages wait until it opens again.

## EHS Chat: talk, without anybody in between {#ehs-chat}
<!-- pages: /pocket/ /pocket/chat/ /files/chat/ · keys: ehs chat app phone android iphone whatsapp messenger message voice call video status moments group walkie talkie sticker poll list meeting osusu bill secret word encrypted once vanish later reminder away taptap relay -->

EHS Chat is the phone app for the [chat of this box](help:files-chat). Everybody who uses the file server is in it already, without a phone number. The same
chats show in the browser. It works at home without internet, and away through TapTap, like EHS Photos and EHS Files.

Get it at [[Apps for your phone]]. It also opens in a browser at `/pocket/chat/`.

| In a chat | What it does |
|---|---|
| **Voice** | Press the microphone and talk, or hold it and let go to send. You can send a voice that is heard only once |
| **Photo** | **Fast**, **Original** with every pixel, or **Once**: it opens one time and is gone, also from the box |
| **Question, List, Meeting** | Cards that everybody fills in together. Who comes to a meeting is reminded an hour before |
| **Osusu** | Who gets the money this time, in which order, and who has paid |
| **Share a bill** | Who still owes you how much |
| **Draw** | The others see your hand write it again |
| **I am here** | Your place on a map, once |
| **Walkie-talkie** | Hold the big button and talk. Who has it open hears you at once. Nothing is kept |

- **Press long on a message** to answer, pass it on, react, pin it, star it, be reminded of it, or make a task of it in Planner. Pull it to the right to answer.
- **Press long on Send** to send it later, or without a sound.
- **Moments** are words, photos, films, voices or drawings for a day. You choose who sees them.
- **What are you doing?** Others see "Driving until 15:00" before they call you.
- **Without the box** you read your last chats and write. It goes by itself when the box is back.
- **Easy** tells you shortly what you missed, translates a message, or answers when you write `@Easy`. He reads only what you ask him about, and only when
  [AI settings](help:ai-setup) allow it.

### Calls

The voice goes through your box, so a call works wherever the app does. When both phones are on the same Wi-Fi, they talk straight to each other, and video is
smooth. Through the box a video call shows a small picture about every second. Up to twelve people can be in a call. Nothing of a call is kept.

### Who can read it?

- Messages are encrypted on the disk of the box. An admin with full rights over the box could still open them.
- Away, the line goes through TapTap's server, which could see it.
- **Set a secret word** in a chat, and tell it to each other in person. Messages are then locked on the phone. Neither TapTap nor the admin can read them. Photos,
  files and cards are not locked by it. If everybody forgets the word, nobody can open those messages again.

### When messages come late

- **Android:** the app keeps a line to your box open, and shows a small sign for it. Under **You › Sounds and the open line**, choose **Let it run while the phone
  sleeps**. Some phones also need the app under "Autostart" in their own settings.
- **iPhone:** Apple lets only its own service wake a closed app. So messages come when iOS lets the app look, and calls ring only while the app is open.

## Back up a phone {#files-backup}
<!-- pages: /files/ /files/backups/ · keys: backup phone camera photos whatsapp folder automatic wifi charging sync app android -->

In the EasyHotSpot app, open **Files › Backup › Back up a folder**:

1. Choose **Photos & videos** (all of them or an album) or **A folder** on the phone, for example WhatsApp media,
   Documents or Download.
2. Choose a folder on the server, or let the app make one. Photos are sorted into one folder per month.
3. Choose **Automatically**, **Only on Wi-Fi** and **Only while charging** as you like.

The app sends only what is new or changed, as originals, through the tunnel. Automatic backups run whenever you
open the app, and every half hour while it stays open. **Back up now** runs it at once. Deleting a photo on the phone never deletes it on the server. The backups
of everyone's phones are listed in **Phone backups** in Files, and [[File server › Storage insights]] warns about
backups that have not completed for three days.

## EHS Photos: your photos go to your own box {#ehs-photos}
<!-- pages: /pocket/ /pocket/photos/ · keys: photos app phone android iphone google photos gallery camera sync automatic background upload original wifi mobile data timeline album guests twins free space cloth story pin hidden edit search -->

1. Open [[Apps for your phone]] and point the phone at the code. On Android press **Get it for Android**. On an iPhone open the page,
   press Share, then **Add to Home Screen**.
2. The app finds the box on the Wi-Fi. Sign in with your name on the box, and say **Yes** to "Keep your photos in your own box?".

On Android every new photo goes to your box by itself, also while the app is closed, as the original and in folders by year and month. Away from home it goes
through [TapTap](help:outside), when your box is open from anywhere.

- **Mobile data:** a small copy goes at once and the original follows on Wi-Fi. You set how many MB a day it may use.
- **The ring** at the top counts what is still to go. **Look after** has the rules, and which folders stay on the phone.
- **Free space on the phone:** the box reads its copy once more. Only what it has whole may leave the phone, and Android asks you again.
- **Find** knows days, places, colours, and words like "screenshots" or "blurred". All of that is worked out in the box. Places come from a list in the box, so no map
  service learns where you were. If you want to search for what is in a photo ("red car"), let the box's AI look at them: that is off until you switch it on.
- **Cloth** shows a year as woven cloth, with one thread for each photo in its colour. You can share it as a picture.
- **Albums** are for you, for people of the box, or for guests. Guests scan a code and put their photos in, without an app.
- **Out of sight** keeps photos behind a PIN. In the file server they still lie in their folder.
- **Edit** keeps the photo before as a version.

On an iPhone the [app](help:iphone-apps) sends new photos when it is open, and in the background when iOS gives it time: often at night, on the charger. The web page cannot send
by itself: choose photos under an album, **Put photos in from this device**.

## EHS Files: phone, box and signature in one app {#ehs-files}
<!-- pages: /pocket/files/ · keys: files app phone android file manager scan scanner camera pdf sign signature approve reject decision workflow desk safe fingerprint bin duplicates clean up storage zip move copy whatsapp -->

Get it from the same page as EHS Photos.

- **Desk** has what waits for your name. Push a request to the right to approve it, or to the left to reject it with a reason. Papers to sign open right there.
- **Sign by holding.** You write your name once. After that you hold the button, and your signature is written while you hold. The phone asks for your finger
  or its PIN first. It is the same [EasySign](help:easysign), with the same ledger.
- **Files** shows the phone and the box side by side. Hold to choose, put things in the basket, and lay them down on the other side.
- **The button in the middle** scans paper: it finds the edges, makes the page straight and white, and makes one PDF from all pages. Then sign it, or send
  it for signing.
- **Clean up** shows what fills the phone, files that are there twice, and old downloads. What you delete lies in a bin for 30 days.
- **Safe** locks files on the phone with your finger. They are sealed with a key that only this phone has. If the phone is lost or the app is removed, they
  are gone, so keep a copy in the box.
- **From any other app** press Share and choose EHS Files: to the box, or to sign.

On an iPhone the [app](help:iphone-apps) sees its own folder and the folders you open for it, also from iCloud Drive. iOS keeps the files of other apps closed.

## EasyProtect: a guard at the gate of your phone {#easyprotect}
<!-- pages: /pocket/protect/ · keys: easyprotect protect security attack attacker hacker virus malware phishing scam trap link sms wifi public hotel cafe dns vpn guard gate firewall spyware apps permissions -->

Get it at [[Apps for your phone]]. It works on every network, with or without your box.

- **Gate:** press **Watch the gate** and say yes to Android's question about a VPN. Nothing goes to a server of ours: the VPN stays inside the phone. Each time an
  app asks for an internet name, the guard looks at it. Known dangerous names get no answer, and the others are asked over a sealed line.
- **Close the gate:** hold the button, and no app has internet any more. Use it when something strange happens. Calls and SMS still work. The same button is in
  the quick settings at the top of Android.
- **Network:** he looks whether the Wi-Fi has a lock, whether somebody stands in the middle, and whether names lead to the right place. On a new Wi-Fi he does it by himself.
- **Link:** share a link or a whole message to EasyProtect before you press it. It shows the real name, goes there without you, and knows the usual tricks: "I sent you
  money by mistake", "send me the code", a bank with one wrong letter.
- **Apps:** which ones may press buttons for you, read your SMS or rule the phone, and did not come from a shop.
- **Phone:** the screen lock, old updates, and other open doors, each with the way to the right setting.
- **Your box:** sign in, and an admin sees what [Shield](help:shield-overview) stops at home. When one person warns of a name and an admin says yes, all EasyProtect phones of the box stop it.

> **Note:** It does not read what is in your pages, messages or files, and so it cannot find a virus inside a file. Nothing protects from everything: keep the updates of the phone on.

Android has one VPN at a time. While the tunnel of the EasyHotSpot app is on, the guard rests.

**Private DNS:** if the settings of Android name a server there, questions go past the guard. Set it to **Automatic**.

**On an iPhone** the guard seals names, looks at the network and behind links. iOS shows no app the other apps. Without the app, open `/pocket/protect/` on your box in Safari
and press **Put the guard in**: a small profile does the same for names.

## The apps on an iPhone {#iphone-apps}
<!-- pages: /pocket/ · keys: iphone ipad ios app install ipa sideloadly altstore testflight apple developer signature photos files easyprotect sos talk -->

GitHub builds the iPhone apps (Actions, **iPhone apps**). Apple lets no app onto an iPhone without a signature, so there are two ways:

1. **With your normal Apple ID, free:** download the `.ipa` file from the release `ios-v…`, and put it on your iPhone with Sideloadly or AltStore on your computer. It runs for
   seven days, then that program renews it. At most three such apps at a time.
2. **With the Apple Developer Program, paid each year:** add four secrets on GitHub (the file `.github/workflows/iphone-apps.yml` names them). Then the apps come through TestFlight.

EasyHotSpot, EHS SOS and EHS Talk are built there too when you press **Run workflow**. On an iPhone EHS SOS and EHS Talk ring only while they are open.

## The apps on your box {#ehs-phone-apps}
<!-- pages: /pocket/ · keys: apk android install update github release phone-v unknown apps play store admin upload -->

Administrators put the apps on the box at [[Apps for your phone]]: **Get the newest from GitHub**, or choose the `.apk` files. Phones load them from the
box without internet. Android asks once whether the browser may install apps.

If an app says **Your password is right, but this box does not have the part for this app yet**, the box needs the newest update: [[System › Updates]].

If Android says **App not installed** for an update, the new one was signed with another key. Remove the old app and install the new one. Your photos in the box stay.
What is in the **Safe** goes with the app: take it out first.

## EasySign: documents signed, sealed and witnessed {#easysign}
<!-- pages: /files/sign/ · keys: easysign sign signature docusign e-signature electronic signature contract agreement lease pdf signed certificate witness send for signing whatsapp qr in person initials -->

[[File server › EasySign]] gets a PDF signed by the people who must sign it, and gives back a PDF that shows it is
signed — and that nobody changed it since.

1. **Choose the PDF**: drop it on the EasySign page, or in Files select a PDF and press **Sign**.
2. **Say who signs**: their name, and if you like an email, a phone number and an **access code** you give them
   separately. **Any order**, or **one after the other** (the next person gets their turn when the one before signed).
3. **Put the fields on the pages**: pick a person, pick **Signature**, **Initials**, **Date signed**, **Full name**,
   **Text** or **Tick box**, and click the page where it goes. Double-click the page for a quick signature; drag a
   field to move it, its corner to resize it.
4. **Send for signing**. Each person gets their own private link: **WhatsApp**, **Copy link**, a **QR code** to scan,
   email when the box can send email — or **Sign here, in person** on your own screen.

The person opens the link on a phone or a computer, reads the document, fills in the yellow places, **draws** their
signature with a finger, a pen or the mouse (or **types** it and picks a style), agrees to sign electronically and
presses **Finish**. They can also **Decline** with a reason. When everybody signed, the signed PDF is ready: it is put
on the file server next to the original (**“… — signed.pdf”**), the people who signed can download it from their link,
and it is emailed to them when the box sends email.

**The signed PDF shows it is signed:**

- every signature sits where you placed it, in an **“EasySigned by”** frame that carries the short id of its ledger
  record; every page carries the document's reference (ES-…) and the fingerprint of the original;
- a **certificate page** at the end: who signed, when, from which address and device, opened when, the events in
  order, the ledger block that seals them, and a **QR code** to check the document;
- a **digital signature** over the whole file, made with the box's own certificate. PDF readers show it: change one
  letter and they say the document was changed after it was signed. To have Adobe Reader show it as *valid* rather
  than only *unaltered*, give people the box's certificate (on the [ledger page](help:easysign-ledger)) to add as a
  trusted identity.

**Checking a copy**: anybody opens `/f/verify/` on the box (or scans the QR code) and drops the PDF. They learn whether
it is **authentic** (not one byte changed), the **unsigned original**, **signed but added to afterwards**, or **changed
after signing**. The same check works on TapTap at `/easysign/verify/`, even when the box is off.

## EasySign with your team {#easysign-team}
<!-- pages: /files/sign/ · keys: easysign share team member colleague manage view follow shared with me sign on the box my signature waiting -->

**Share** an envelope with people of the file server, like any file: **Can view** follows it (who signed, the links'
state, the PDFs), **Can manage** can also send reminders, add signers to a draft, give links and withdraw it. They find
it under **Shared with me** on the EasySign page, and get the signed PDF in Files when it is complete.

**A team member as a signer**: in **Say who signs**, press **Add a team member** and pick them. They get a notification
on the box, and the document waits for them under **Waiting for my signature** — press **Sign** there, no link to
send. Team members who signed see the envelope and its signed PDF afterwards.

## The EasySign ledger and the sentinel network {#easysign-ledger}
<!-- pages: /files/sign/ledger/ · keys: ledger blockchain block chain tamper proof immutable witness sentinel alarm rewrite fork hash merkle certificate trusted adobe -->

Every step of every document — sent, opened, signed, declined, withdrawn, completed — is a record in the EasySign
**ledger**. Each record carries the fingerprint of the one before it, so changing one breaks every one after it. Each
minute the new records are sealed into a **block** that the box signs with its own key.

- **The database itself refuses** to change or remove a ledger record: not even the box's own programs can.
- **Every hour the box recomputes the whole ledger**. Someone who goes around the database is caught, and it becomes
  an **alarm** (on the ledger page, and sent to TapTap).
- **Other boxes are witnesses** (the *sentinel* network): the box gives TapTap the fingerprints of its blocks; TapTap
  hands each block to other EasySign boxes, which check it and sign that they saw it — and TapTap signs too. A box
  that rewrote its history shows other fingerprints than the ones its witnesses hold, and TapTap refuses them. When a
  box sees another box show two different blocks at the same height, it raises an alarm.
- **TapTap keeps the proofs of completed documents** — their fingerprints and where they sit in a block, never the
  documents or the names — so a signed PDF can be checked on TapTap even when its box is off or gone.

[[File server › EasySign]] › **Ledger** shows whether the ledger adds up, the blocks with the servers that witnessed
them, the latest records, the servers this box witnesses and any alarms. Administrators can **Sync now**, switch the
sentinel off (then nothing leaves the box), choose how many days people have to sign, and download the box's
signing certificate.

## File server settings {#files-settings}
<!-- pages: /files/settings/ · keys: settings largest file size quota default trash bin days versions links expire chat spill admins private -->

[[File server › File server settings]] sets the largest file, the default space per person, how long the Bin keeps
files, how many old versions are kept, whether share links are allowed and how long they may last, chat on or off,
filling the emptiest drive when one is full, and whether administrators may open everyone's personal files.
