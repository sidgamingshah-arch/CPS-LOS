# Build the React app, then serve the static bundle with an unprivileged nginx (review SEC-06).
# Base images are pinned by digest; Dependabot (.github/dependabot.yml) proposes the bumps.
FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS build
WORKDIR /app
# Locked install: exactly the versions package-lock.json records, or the build fails.
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Baked at build time; browser reaches the gateway on the host-published port.
ARG VITE_GATEWAY_URL=http://localhost:8080
ENV VITE_GATEWAY_URL=$VITE_GATEWAY_URL
RUN npm run build

# nginx-unprivileged runs as uid 101 and cannot bind a port below 1024, so it listens on 8080
# (nginx.conf). docker-compose.yml publishes it on the host's 5173.
FROM nginxinc/nginx-unprivileged:1.28-alpine@sha256:7377697a821c131a924a7105fafbe7414db4e9fcc77a6f08f776f33f141ec3f8
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
USER 101
EXPOSE 8080
