# images

Container images built from public software. Nothing here is secret:
configuration and credentials are supplied when a container runs, never at
build time.

| Image | Contents | Build file |
|---|---|---|
| `ghcr.io/joshrdane/caddy` | official Caddy plus the [Cloudflare DNS module](https://github.com/caddy-dns/cloudflare) | [`caddy/`](caddy/) |

Each workflow builds its image, checks it, and publishes it only if the checks
pass. Base images and actions are pinned by digest or commit; Renovate proposes
updates. Use an image by digest.

When updating Caddy, change both base images in the build file and `TAG` in the
workflow together.
