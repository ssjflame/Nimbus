# Privacy

Nimbus runs on your own devices. There is no Nimbus account, no Nimbus cloud and no analytics or tracking. Your
library, profiles, watch progress, lists, passwords and keys stay on the device running your Nimbus server (and on
devices you link to it yourself).

## What leaves your devices, and when

| Goes to | What is sent | When |
|---|---|---|
| [TMDB](https://www.themoviedb.org/) (`api.themoviedb.org`, `image.tmdb.org`) | Searches and title IDs for film/TV details, posters and art; your server's IP address | Browsing, matching files, Home rows |
| [fanart.tv](https://fanart.tv/) | Title IDs, for logos and extra art | Only if you add a fanart.tv key |
| OpenSubtitles / SubDL | Title, season/episode and language, to find subtitles | Only if you add their keys and search or auto-download subtitles |
| YouTube (`youtube-nocookie.com`) | The trailer's video ID; YouTube sees the viewer's IP | Only when a trailer plays |
| GitHub (`api.github.com`, `github.com`) | A check for a newer release; downloading it | Update checks in the apps |
| Remote-access relays (iroh, run by n0.computer, or relays you set) | Encrypted traffic between your own devices when they can't connect directly; the relay sees IP addresses and device IDs, never the content | Only for "Works anywhere" connections between your devices |
| An address lookup service you choose (e.g. `api.ipify.org`) | A request that reveals your public IP | Only if you set one up for port-forward remote access |
| Your own Prowlarr / qBittorrent / VPN app | Searches and downloads you start | Only if you connect them |
| Google Drive (via rclone) | File reads/writes in the folders you connect | Only if you set up a Drive library |
| [Disqus](https://disqus.com/) (`*.disqus.com`, `*.disquscdn.com`) | The thread you open (a TMDB title or episode id), the viewer's IP address and browser details; Disqus is a third-party service with its own cookies, sign-in, analytics and ads (see its [privacy policy](https://help.disqus.com/en/articles/1717103-disqus-privacy-policy)) | Only if the server's owner sets up comments, and only when someone presses "Show comments". It runs sandboxed: Disqus can't see your library, account or anything else in Nimbus. Profiles with parental limits never load it unless the owner allows it |

Nothing is sent to the people who make Nimbus.

## Sharing with other people

People you invite to your server see only what their role and your settings allow. The owner can see which of
their devices are connected and recent activity on the server. Linked servers exchange library listings and stream
files only as their owners' settings allow; requests between servers are signed.

## Your data

- Server data lives in the server's data folder (on a Mac: `~/Library/Application Support/Nimbus`). Deleting it
  removes everything Nimbus stored.
- Backups you make include your settings; "include keys" backups also include API keys and account data, so keep
  those files private.

Questions: open an issue on [GitHub](https://github.com/ssjflame/Nimbus/issues).
