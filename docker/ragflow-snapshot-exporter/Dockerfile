FROM golang:1.23-bookworm AS builder

WORKDIR /src

COPY go.mod go.sum ./
RUN go mod download

COPY *.go ./
RUN CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -ldflags="-s -w" -o /out/ragflow-snapshot-exporter .

FROM debian:bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    openssh-client \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -u 1000 -m -s /bin/bash appuser

COPY --from=builder /out/ragflow-snapshot-exporter /usr/local/bin/ragflow-snapshot-exporter

USER appuser
ENTRYPOINT ["/usr/local/bin/ragflow-snapshot-exporter"]
