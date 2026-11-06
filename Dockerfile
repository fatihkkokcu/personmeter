# syntax=docker/dockerfile:1
# Production image for the Go application (Coolify builds this file).
# The legacy Django image lives in docker/django.Dockerfile.

FROM golang:1.27-alpine AS build
ARG TAILWIND_VERSION=v4.3.4
ARG TARGETARCH
ARG SOURCE_COMMIT=dev
# The Tailwind standalone binary needs the C++ runtime on Alpine.
RUN apk add --no-cache libstdc++ libgcc \
 && arch="$([ "$TARGETARCH" = "arm64" ] && echo arm64 || echo x64)" \
 && wget -qO /usr/local/bin/tailwindcss \
      "https://github.com/tailwindlabs/tailwindcss/releases/download/${TAILWIND_VERSION}/tailwindcss-linux-${arch}-musl" \
 && chmod +x /usr/local/bin/tailwindcss
WORKDIR /src
COPY go.mod go.sum ./
RUN --mount=type=cache,target=/go/pkg/mod go mod download
COPY . .
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    go tool templ generate -log-level warn \
 && tailwindcss -i web/styles/app.css -o web/static/app.css --minify \
 && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w -X main.version=${SOURCE_COMMIT}" \
      -o /out/personmeter ./cmd/personmeter

FROM alpine:3.24
RUN apk add --no-cache ca-certificates tzdata \
 && adduser -D -H -u 10001 app \
 && mkdir -p /data/media && chown app /data/media
COPY --from=build /out/personmeter /usr/local/bin/personmeter
USER app
ENV PORT=8080 \
    MEDIA_LOCAL_DIR=/data/media
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=30s --retries=3 CMD ["personmeter", "healthcheck"]
ENTRYPOINT ["personmeter"]
CMD ["serve"]
