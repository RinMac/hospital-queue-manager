# CareFlow mobile app

The mobile app is the same CareFlow pages the Flask server already serves
(reception, doctor console, patient tabs, one email login that routes by role),
delivered two ways:

## 1. Installable web app (PWA): Android and iPhone

The server now has a web app manifest, app icons, a service worker and an
offline page (`/manifest.webmanifest`, `/sw.js`, `/offline`).

* **iPhone (Safari):** open the server address, tap Share, then *Add to Home Screen*.
* **Android (Chrome):** open the server address, menu, then *Add to Home screen* / *Install app*.

Chrome and Safari only treat it as a full app (own window, offline page,
install prompt) when the site is on **HTTPS** (or `localhost`). Over plain
`http://192.168.x.x:5000` on the clinic Wi-Fi it still adds a home-screen icon,
but Android opens it like a browser tab. Host the server with HTTPS to get the
full PWA.

## 2. Android app (APK), built with Capacitor

`mobile/` is a small Capacitor app. On first launch it asks for the clinic's
server address (the one `python app.py` prints, e.g. `192.168.1.5:5000`),
remembers it, and then opens CareFlow full screen. If the server can't be
reached it shows a *Try again / Change clinic server* screen. The Android back
button goes back a page.

**Get the APK without installing anything:** every push that touches `mobile/`
runs the *Android APK* workflow on GitHub (Actions tab). Open the run and
download **CareFlow-android-apk** from *Artifacts*. Copy `CareFlow.apk` to the
phone and open it (allow "install unknown apps" for your file manager once).

**Build it yourself** (needs Node 24, JDK 21 and Android Studio / the Android SDK):

```bash
cd mobile
npm ci
npx cap sync android
cd android && ./gradlew assembleDebug     # app/build/outputs/apk/debug/app-debug.apk
# or: npx cap open android   (opens Android Studio)
```

The APK is a debug build, fine for installing on clinic phones. A Play Store
release needs a signing key (`./gradlew bundleRelease` with your keystore).

Change the icon or splash: edit the PNGs in `mobile/assets/`, then
`npx capacitor-assets generate --android`.

| File | What it is |
|------|------------|
| `capacitor.config.json` | App id `clinic.careflow.app`, allows plain-HTTP servers on the Wi-Fi |
| `www/index.html` | First screen: asks for / remembers the server address |
| `www/error.html` | Shown when the server can't be reached |
| `android/` | Generated Android project (MainActivity adds the back-button handling) |
