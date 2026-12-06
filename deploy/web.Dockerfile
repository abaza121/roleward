# Local production shape for the Roleward web shell (plan section 7.6, decision D-34). Like the API
# image in `deploy/Dockerfile`, this is not a deployment: nothing here decides a host, a domain, a TLS
# terminator, a CDN or a provider. It builds the reviewed source and serves the resulting files.
#
# The build context is the repository root rather than `frontend/`, because the one file this image
# needs that is not part of the web workspace — `deploy/nginx.conf` — lives beside this Dockerfile.
# `deploy/web.Dockerfile.dockerignore` keeps everything else out of the context, so the daemon never
# receives the backend sources, a database file, a `.env` or the local `node_modules`.
#
# The base is Node 24 rather than the card's illustrative 22: `frontend/package.json` declares
# `"engines": {"node": ">=24.0.0"}`, so 24 is the version the workspace actually builds under.
# `npm ci` is used, not `npm install`, because it installs exactly `package-lock.json` and fails when
# the two disagree — an image must not silently resolve a different dependency set than the one the
# repository reviewed. Both images are digest-pinned for the reason given in `deploy/Dockerfile`.
FROM node:24-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f AS builder

WORKDIR /app/frontend

# Dependency layer first: the manifest and lockfile change far less often than the sources, so
# `npm ci` is cached across ordinary source edits.
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

# `npm run build` runs `tsc --noEmit && vite build`, so a type error fails the image build rather
# than shipping a shell the type checker never accepted. The output is `dist/`.
COPY frontend/ ./
RUN npm run build

# Runtime stage: nginx serves the static files. `node`, npm, the lockfile and `node_modules` are
# deliberately absent from the final image, so a served container runs no package manager and holds
# no build toolchain.
FROM nginx:1.29-alpine@sha256:5616878291a2eed594aee8db4dade5878cf7edcb475e59193904b198d9b830de AS runtime

# The minimal server block replaces the image's default: SPA fallback for unknown paths, no tracking
# header, no TLS, no domain and no upstream. `deploy/nginx.conf` documents each decision.
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf

# Only the built assets are copied, never the sources: a served image carries what the browser
# requests and nothing a reader of the image could mistake for editable application code.
COPY --from=builder /app/frontend/dist /usr/share/nginx/html

# 80 is the port the nginx image serves; compose publishes it on the host's 8080.
EXPOSE 80
