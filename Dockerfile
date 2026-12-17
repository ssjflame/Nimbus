# Nimbus server in a container: the Rust core, the web app and ffmpeg. Build from the repository root:
#   docker build -t nimbus .
# Run (see docs/docker.md):
#   docker run -d -p 8080:8080 -v nimbus-data:/data -v /path/to/your/films:/media:ro ghcr.io/ssjflame/nimbus

FROM rust:1-bookworm AS build
WORKDIR /src
# the server embeds a couple of files from the web app, so both folders keep their repository layout
COPY server-rs ./server-rs
COPY server/static ./server/static
WORKDIR /src/server-rs
RUN cargo build --release --bin nimbus-server

FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates tini \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /src/server-rs/target/release/nimbus-server /usr/local/bin/nimbus-server
COPY server/static /app/static
ENV NIMBUS_DATA_DIR=/data \
    NIMBUS_LIBRARY=/media \
    NIMBUS_STATIC=/app/static \
    NIMBUS_LAN=1 \
    PORT=8080
VOLUME ["/data", "/media"]
EXPOSE 8080
ENTRYPOINT ["tini", "--", "nimbus-server"]
