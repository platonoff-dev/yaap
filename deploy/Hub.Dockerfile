FROM ghcr.io/astral-sh/uv:0.13.10 AS uv
FROM python:3.12-slim-bookworm
COPY --from=uv /uv /usr/local/bin/
ARG KUBECTL=v1.37.2
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git && rm -rf /var/lib/apt/lists/* \
 && base=https://dl.k8s.io/release/${KUBECTL}/bin/linux/$(dpkg --print-architecture) \
 && curl -fsSL "$base/kubectl" -o /usr/local/bin/kubectl \
 && echo "$(curl -fsSL "$base/kubectl.sha256")  /usr/local/bin/kubectl" | sha256sum -c - \
 && chmod 755 /usr/local/bin/kubectl
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY yaap ./yaap
COPY deploy/providers.pod.json ./providers.json
RUN uv sync --frozen --no-dev --no-editable && mkdir -p /data && chown 1000:1000 /data
ENV HOME=/data
USER 1000:1000
ENTRYPOINT ["/app/.venv/bin/yaap","--state","/data","serve"]
CMD ["--driver","k3s","--host","0.0.0.0"]
