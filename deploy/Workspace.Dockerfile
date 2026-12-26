FROM node:24-bookworm-slim AS node
FROM python:3.12-bookworm
COPY --from=node /usr/local/ /usr/local/
RUN npm install -g --no-audit --no-fund \
    @agentclientprotocol/claude-agent-acp@0.120.1 @agentclientprotocol/codex-acp@2.18.0 \
    @google/gemini-cli@0.74.1 opencode-ai@1.19.6 \
 && npm cache clean --force \
 && git --version && python3 --version && opencode --version \
 && mkdir -p /work && chown 1000:1000 /work
USER 1000:1000
ENV HOME=/work
WORKDIR /work
CMD ["sleep","infinity"]
