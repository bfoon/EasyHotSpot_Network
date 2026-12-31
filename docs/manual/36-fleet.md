---
title: Vehicle fleet
icon: bi-truck
summary: Your vehicles on a live map, trips and any day once more, alarms, drivers, fuel, service and costs.
pages: /fleet/
---

Cars, vans, trucks, buses, motorbikes, tractors and boats on one map. A vehicle needs a GPS tracker with a SIM card, or simply a phone that stays in it.

## Your first vehicle {#fleet}
<!-- pages: /fleet/ · keys: fleet vehicle car van truck bus motorbike gps tracker imei sim apn server port 5023 teltonika fmb gt06 concox jimi coban tk103 gps103 sinotrack h02 st-901 traccar client phone osmand live map add -->

1. Switch **Vehicle fleet** on in [[System › Modules]] and press **Apply** at the top.
2. Open [[Overview › Fleet]], then **Garage**, **A vehicle**. Give it a name, and the number of its tracker (IMEI, 15 digits).
3. The page then says how the tracker finds this box: usually two text messages to the number of its SIM card.

No tracker yet? Tick **A phone in the car is the tracker** and install the app *Traccar Client* on it. The page shows what to write into it.

**One port for all makers.** The box hears which language a tracker speaks: GT06 (Concox, Jimi and many others), Teltonika, H02 (SinoTrack), GPS103 and TK103
(Coban, Xexun). Trackers that nobody knows are not listened to. They stand in the garage under **Somebody knocks**; press one to give it a vehicle.

**How trackers on the road reach the box**

| Your box | What to do |
|---|---|
| has a public address | *Settings*: open the port to the internet, press **Apply** |
| has none, and you use phones | *Settings*: switch **From anywhere** on. It goes through TapTap |
| has none, and you use trackers | Let them call a Traccar server on the internet. Write its address and token into *Settings*, and the box asks it twice a minute |

> **Careful:** These trackers prove who they are with nothing but their number. Somebody who knows it could send a wrong place. Keep the numbers to yourself.

**On the live map** press a vehicle to see its speed, engine and driver, and to follow it. **Who is nearest?** shows who can be at a place first.
**Link for a customer** makes an address that shows this one vehicle, and about how many minutes are left, until its time is over. No plate and no driver stand there.

## Any day once more {#fleet-day}
<!-- pages: /fleet/ · keys: fleet history replay play day trip route where was driver note private kilometres csv excel -->

**Any day again** shows the 24 hours of each vehicle as a band. Press **Play** and all of them drive their day once more, or pull along a band with the finger.
Press a name to see only that vehicle. Under the map stand the trips: from, to, kilometres, fastest speed, and how long the engine ran while it stood.
Press a trip to say who drove, write a note, or mark it as private.

A trip ends when the vehicle stood for five minutes. When a tracker had no network, it sends its places later, and the trips are put right.

## Alarms and places {#fleet-alarms}
<!-- pages: /fleet/ · keys: fleet alarm alert speeding too fast tow stolen theft sos help button geofence zone place border night silent engine stop immobilise relay power cut -->

- **At once:** help button, a hard knock, moving with the engine off (somebody tows it away), a place where it must not go.
- **Look at it:** much too fast, driving outside working hours, a tracker without power, silent on the road, service or papers due.
- **To know:** hard braking and starting, arriving and leaving.

They stand on the map and go out over your [alert channels](help:alerts). **New place** marks your yard, a customer or a forbidden area; tick there if you want to hear who comes and goes.

**A stolen vehicle:** if a mechanic built a relay into it, write the two commands of its tracker into the vehicle, under *More about the tracker*. Then administrators can
**keep it from starting**. The box sends that only while the vehicle surely stands: its place is not older than three minutes, and it has not moved for two. Never on the road.

## Garage, fuel and costs {#fleet-garage}
<!-- pages: /fleet/ · keys: fleet garage driver licence fuel litres consumption service oil brakes insurance inspection tax cost per kilometre report score idle -->

- **Service:** *oil every 5,000 km, brakes every year*. A bar shows how near it is. Press **Done** and it counts anew.
- **Papers:** insurance, inspection, road tax and licences. You hear of it two weeks before they end.
- **Fuel:** write down litres and whether the tank is full. From one full tank to the next the box knows what a vehicle drinks, and says so when it does not add up.
- **Reports:** kilometres, costs, what a kilometre costs, and how calmly each driver drives (100 is calm). **All trips for Sheets or Excel** is the full list.

**Fair to drivers.** Only administrators, and the people named in *Settings*, see the fleet. Tick **Outside working hours its way is not kept** for a vehicle that goes home with somebody.
Tell your drivers that their vehicles are followed; in many countries that is the law. Ways are deleted after 180 days, or after what you set. The kilometres stay.
