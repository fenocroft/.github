FROM scratch
ARG SOURCE
LABEL org.opencontainers.image.source=$SOURCE
COPY ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY plugin /usr/bin/feno-mcp-plugin
USER 65532:65532
ENTRYPOINT ["/usr/bin/feno-mcp-plugin"]
