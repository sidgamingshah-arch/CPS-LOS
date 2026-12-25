# Build the React app, then serve the static bundle with an unprivileged nginx (review SEC-06).
# Base images are pinned by digest; Dependabot (.github/dependabot.yml) proposes the bumps.
FROM node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400 AS build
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
FROM nginxinc/nginx-unprivileged:1.31-alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
USER 101
EXPOSE 8080
