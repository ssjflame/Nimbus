# Nimbus for Android

Phones, foldables, tablets and Android TV / Google TV / Fire TV. Kotlin + Jetpack Compose.

- `data/` — server API (OkHttp), sign-in session (DataStore), pairing links, LAN discovery, certificate pinning
- `sync/` — offline-first copy of a profile's progress, lists and ratings with a push queue (pure Kotlin, unit-tested)
- `ui/` — onboarding (QR / 9-digit pairing code / password), profile picker, browse screens, details, player

Build: `./gradlew assembleDebug` (Android SDK 35, JDK 17). CI builds every push and attaches `Nimbus-android.apk` to releases.
The APK is signed with the public debug key in `app/nimbus-debug.keystore` so builds install over each other.
