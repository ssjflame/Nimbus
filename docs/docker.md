# Running the Nimbus server in Docker

The image holds the Nimbus server (Rust), the web app and ffmpeg. It is for a NAS, a home server or any always-on
computer. Your phones, TVs and computers then connect to it like to any other Nimbus server.

```
docker run -d --name nimbus \
  -p 8080:8080 \
  -v nimbus-data:/data \
  -v /path/to/your/films:/media:ro \
  ghcr.io/ssjflame/nimbus:latest
```

Open `http://<the computer's address>:8080` in a browser and create the owner account.

| What | Where |
|---|---|
| `/media` | your library (mount read-only if you like; Nimbus only needs to read it, unless you use its clean-up and convert tools, then mount it read-write) |
| `/data` | Nimbus's own files: accounts, profiles, watch progress, picture caches. Keep this volume to keep your data |
| `8080` | the web app and API. Change it with `-e PORT=...` |

Docker Compose:

```yaml
services:
  nimbus:
    image: ghcr.io/ssjflame/nimbus:latest
    ports: ["8080:8080"]
    volumes:
      - nimbus-data:/data
      - /path/to/your/films:/media
    restart: unless-stopped
volumes:
  nimbus-data:
```

Build it yourself from a checkout: `docker build -t nimbus .`

Notes
- Hardware video encoding (VideoToolbox) is a Mac feature; in the container, conversions use the CPU.
- For access from outside your home, Nimbus's built-in remote access (iroh) works without port forwarding.
