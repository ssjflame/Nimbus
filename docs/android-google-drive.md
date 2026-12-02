# Google Drive on the phone (Storage, "Nimbus on this phone")

The Android app can copy and move films and shows to Google Drive by itself, with no computer involved. It signs in
with Google's own sign-in sheet and then uses Drive's normal web API. Moved titles can stay in the library: they play
straight from Drive. A Drive folder that a computer filled (for example with rclone, `gdrive:Nimbus/movies` and
`gdrive:Nimbus/shows`) can be shown in the phone's library too.

## One-time setup for whoever builds the app

Google only lets apps it knows ask for access to Drive. There's no key or secret to put into Nimbus. Google recognises
the app from its package name and the certificate it was signed with.

1. Go to <https://console.cloud.google.com> and create a project (any name).
2. **APIs & Services → Library**: turn on the **Google Drive API**.
3. **APIs & Services → OAuth consent screen**: choose *External*, fill in the app name, and add your own Google account
   (and anyone else who'll use it) under **Test users**. You don't need verification while it's in testing.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**, type **Android**:
   - Package name: `app.nimbus.android`
   - SHA-1 certificate fingerprint of the key that signs your build. For a debug build that's
     `keytool -list -v -keystore ~/.android/debug.keystore -alias androiddebugkey -storepass android -keypass android`.
     For a release build, use your release keystore. Each signing key needs its own Android client.
5. Install the app, open **You → Storage → Add a place → Google Drive**, and sign in.

If you skip this, the app says *"Google sign-in isn't set up for this copy of Nimbus yet"* when you add Google Drive.
Everything else in Storage still works: folders, SD cards, USB drives, and other apps through the Android picker.

## What it can do

| | On the phone alone | Needs a computer |
|---|---|---|
| Copy or move to Google Drive (resumable, MD5-checked) | ✓ | |
| Copy or move to a folder, SD card or USB drive (Android picker) | ✓ | |
| Copy or move to another cloud app that shows up in the Android picker (OneDrive, Dropbox, Nextcloud…) | ✓ (if that app supports it) | |
| Bring a title back from Drive into the phone's library | ✓ | |
| Play titles that live on Drive | ✓ | |
| S3, WebDAV, SFTP, Mega and other rclone providers | | ✓ (the computer's Storage) |
| Copies that keep going with the phone switched off | | ✓ ("Do this on <computer>") |

Notes:
- **Access level:** Nimbus asks for full Drive access (`auth/drive`) so it can see files a computer put in
  `Nimbus/movies` and `Nimbus/shows`. With the narrower `drive.file` access it would only see files it uploaded itself.
  For a personal project this is fine as a test app. Publishing it to other people would need Google's verification.
- **When jobs run:** they run in the background with a progress notification and resume after the app is closed or
  the phone restarts. The "Only on Wi-Fi" and "Only while charging" options are in Storage.
- **Moving:** a move copies each file, checks it (Drive: the MD5 Drive reports against the phone's own; folders: the
  size), and only then removes the original. If Nimbus may only *read* a library folder (folders added before this
  version), the originals are kept and the job says so. Remove the folder and add it again in **Library on this
  device** to allow moving.
