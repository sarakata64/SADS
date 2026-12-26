---
name: docker-deploy
description: How to containerise, serve and observe an application with Docker Compose, Nginx and GitHub Actions.
---

# docker-deploy

Applies when the task touches Dockerfiles, Compose files, Nginx, CI workflows, object storage or monitoring. Otherwise ignore this skill.

- Dockerfiles: multi-stage builds, a pinned base image tag, a non-root user, a `.dockerignore`, and a health check. No secret in any layer, build argument or image.
- Compose: services read secrets from an uncommitted `.env`; commit only a `.env.example` with placeholders. Named volumes for data; health checks and `depends_on` conditions instead of sleeps.
- Nginx: TLS 1.3 preferred with hybrid post-quantum key exchange (`X25519MLKEM768`, which needs OpenSSL 3.5 or later) and TLS 1.2 as the minimum for older clients; see the post-quantum-crypto skill; HSTS and security headers, `client_max_body_size` sized for the uploads the app accepts, explicit proxy timeouts. Check the configuration with `nginx -t`.
- GitHub Actions: a minimal `permissions:` block, actions pinned to a version or commit, secrets only through `secrets.*`, never echoed. A workflow may build and test; deploying is a human-approved step, not something you trigger.
- Object storage (S3-compatible, for example Cloudflare R2): private buckets, multipart upload for large files, short-lived signed URLs, and no credentials in the client.
- Observability: structured (JSON) logs without secrets or personal data, OpenTelemetry traces across services, a Prometheus metrics endpoint, Grafana dashboards and alert rules kept as files in the repository.
- Before finishing, validate what you can locally (`docker compose config`, `docker build`, `nginx -t` in a container) and report the commands and results. If Docker is not available, say so.
