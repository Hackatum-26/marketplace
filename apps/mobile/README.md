# Doel Site

An Expo app for sharing deliveries, notes and task updates with a nearby crew
without internet. The sample project starts with 650 of 1,000 bricks on site.

## Android Nearby Sync

Nearby Sync needs Google Play services and an Android build of Doel with the
native module included. From this directory, with Node 24 LTS (24.3+) or Node 26
and an Android SDK configured:

```sh
npm ci
npx expo run:android --variant release
```

Install the same release build on each phone for a demo without Metro. Keep
Bluetooth and Wi-Fi enabled, turn off mobile data and disconnect from any
Wi-Fi access point. On each phone, open **Nearby sync** and select **Start
nearby sync**. Select a teammate's phone and compare the code on both screens
before confirming. Connect another teammate the same way to add a peer.

After pairing, each link exchanges its existing site log. A new update is saved
before it is forwarded to the other connected phones. A phone receiving the
same update from more than one teammate counts it once. For a three-phone demo,
pair A with B and B with C, then record a delivery of 350 bricks on A. C should
show 1,000 bricks even without an A–C connection.

Keep the app in the foreground. Returning to the site log keeps sync running.
Leaving the app in the background ends discovery and connections. Start sync
and pair again to catch up later.

## QR handoff and preview

Tap an entry in the log to show its QR code. On the receiving phone, open
**Nearby sync** and select **Scan QR update**. The camera scan needs a physical
device. QR also works on iOS and in Expo Go, where the Nearby module is absent.

```sh
npm run web
npm run typecheck
npm test
```

The sample app supports one project and keeps physical inventory on each
device. The sender's name and update travel with a QR code, so show it to the
intended recipient.
