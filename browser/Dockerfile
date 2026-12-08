# Mullvad Browser, run by burnbox inside the VPN's network namespace.
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0

# Pinned release. When bumping, check the .asc signature against the Tor Browser
# Developers signing key (EF6E 286D DA85 EA2A 4BA7 DE68 4E2C 6E87 9329 8290)
# before updating the hash.
ARG VERSION=16.0.3
ARG SHA256=73deadb98edae3ca88d6607681bd904e9cba61efd429386970e2ee5749f86bed

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl xz-utils iproute2 libgtk-3-0t64 libdbus-glib-1-2 libasound2t64 libx11-xcb1 \
 && curl -fsSLo /tmp/browser.tar.xz \
      "https://github.com/mullvad/mullvad-browser/releases/download/$VERSION/mullvad-browser-linux-x86_64-$VERSION.tar.xz" \
 && echo "$SHA256  /tmp/browser.tar.xz" | sha256sum -c - \
 && tar -xJf /tmp/browser.tar.xz -C /opt \
 && rm /tmp/browser.tar.xz \
 && chmod -R a+rwX /opt/mullvad-browser \
 && apt-get purge -y curl xz-utils \
 && apt-get autoremove -y \
 && rm -rf /var/lib/apt/lists/*
