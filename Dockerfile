# syntax=docker/dockerfile:1

# The only runtime base is pinned to the linux/amd64 manifest digest requested by
# the release policy. Stable and rolling builds differ only in the staged artifact.
FROM --platform=linux/amd64 nvidia/cuda:12.8.0-runtime-ubuntu22.04@sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922 AS runtime

ARG ONECAT_CHANNEL
ARG ONECAT_VERSION
ARG ONECAT_REVISION
ARG ONECAT_UPSTREAM_REPOSITORY
ARG ONECAT_UPSTREAM_REF
ARG ONECAT_TAG
ARG ONECAT_CREATED
ARG ONECAT_ARTIFACT_NAME
ARG ONECAT_ARTIFACT_SHA256
ARG ONECAT_ARTIFACT_SIZE
ARG ONECAT_V100_HARDWARE_VALIDATED

LABEL org.opencontainers.image.title="1CatRT (SM70)" \
      org.opencontainers.image.description="Native 1CatRT SM70 CUDA 12.8 inference engine packaged for NVIDIA Tesla V100" \
      org.opencontainers.image.version="${ONECAT_VERSION}" \
      org.opencontainers.image.revision="${ONECAT_REVISION}" \
      org.opencontainers.image.created="${ONECAT_CREATED}" \
      org.opencontainers.image.source="https://github.com/DSYZayn/1CatRT-docker" \
      org.opencontainers.image.url="https://github.com/DSYZayn/1CatRT-docker" \
      org.opencontainers.image.documentation="https://github.com/DSYZayn/1CatRT-docker#readme" \
      org.opencontainers.image.vendor="DSYZayn community packaging" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.base.name="nvidia/cuda:12.8.0-runtime-ubuntu22.04" \
      org.opencontainers.image.base.digest="sha256:a5dc56795348ea8fe46305612afaf7f9882cb438b08a582d4e5bd762369d7922" \
      io.github.1catrt.channel="${ONECAT_CHANNEL}" \
      io.github.1catrt.version="${ONECAT_VERSION}" \
      io.github.1catrt.tag="${ONECAT_TAG}" \
      io.github.1catrt.source.sha="${ONECAT_REVISION}" \
      io.github.1catrt.upstream.repository="${ONECAT_UPSTREAM_REPOSITORY}" \
      io.github.1catrt.upstream.ref="${ONECAT_UPSTREAM_REF}" \
      io.github.1catrt.artifact.name="${ONECAT_ARTIFACT_NAME}" \
      io.github.1catrt.artifact.sha256="${ONECAT_ARTIFACT_SHA256}" \
      io.github.1catrt.artifact.size="${ONECAT_ARTIFACT_SIZE}" \
      io.github.1catrt.artifact.type="thin" \
      io.github.1catrt.cuda.version="12.8" \
      io.github.1catrt.sm70.aot="true" \
      io.github.1catrt.platform="linux/amd64" \
      io.github.1catrt.v100-hardware-validated="${ONECAT_V100_HARDWARE_VALIDATED}"

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 onecat \
    && useradd --uid 1000 --gid onecat --create-home --shell /usr/sbin/nologin onecat \
    && install -d -m 0775 -o onecat -g onecat /var/cache/onecat /var/cache/onecat/packs /models

COPY --chown=root:root artifact/bin/onecat /usr/local/bin/onecat
COPY --chown=root:root artifact/lib/lib1cat_sm70.so /usr/local/lib/lib1cat_sm70.so
COPY --chown=root:root licenses /usr/local/share/licenses/1catrt
COPY --chown=root:root provenance.json /usr/local/share/1catrt/provenance.json

RUN chmod 0755 /usr/local/bin/onecat /usr/local/lib/lib1cat_sm70.so \
    && chmod 0644 /usr/local/share/licenses/1catrt/LICENSE /usr/local/share/licenses/1catrt/NOTICE /usr/local/share/1catrt/provenance.json \
    && ldconfig

ENV LD_LIBRARY_PATH="/usr/local/lib" \
    ONECAT_BACKEND_LIB_DIR="/usr/local/lib" \
    ONECAT_CACHE_DIR="/var/cache/onecat/packs" \
    HOME="/home/onecat"

VOLUME ["/models", "/var/cache/onecat"]
EXPOSE 18000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD curl -fsS --max-time 4 http://127.0.0.1:18000/health >/dev/null || exit 1

USER onecat:onecat
ENTRYPOINT ["onecat"]
CMD ["doctor"]
