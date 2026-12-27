# LibreSpeed's command-line tool, which tests the server's internet speed.
# Unpack on the builder. The final image and executable match the target server.
FROM --platform=$BUILDPLATFORM python:3.12-slim AS speed-amd64
ADD --checksum=sha256:78c94e6e9cdd69bc4c3fb393ef12a132363a0e9b3f725c5cfd193de5b66e11de https://github.com/librespeed/speedtest-cli/releases/download/v1.0.15/librespeed-cli_1.0.15_linux_amd64.tar.gz /tmp/librespeed.tar.gz

FROM --platform=$BUILDPLATFORM python:3.12-slim AS speed-arm64
ADD --checksum=sha256:ebba182d9bc9cda28f2e1c3be829d71acd2440d4794b7aa7998ce4e40e8a2f0f https://github.com/librespeed/speedtest-cli/releases/download/v1.0.15/librespeed-cli_1.0.15_linux_arm64.tar.gz /tmp/librespeed.tar.gz

FROM speed-${TARGETARCH} AS librespeed
RUN mkdir /out && tar -xzf /tmp/librespeed.tar.gz -C /out librespeed-cli LICENSE

FROM python:3.12-slim
WORKDIR /app
RUN python -m pip install --no-cache-dir --only-binary=:all: argon2-cffi==25.1.0
COPY hub ./hub
COPY agent ./agent
COPY web ./web
COPY VERSION ./
COPY LICENSE ./
COPY --from=librespeed /out/librespeed-cli /usr/local/bin/librespeed-cli
COPY --from=librespeed /out/LICENSE /usr/local/share/librespeed-cli/LICENSE
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
CMD ["python3", "-m", "hub.server"]
