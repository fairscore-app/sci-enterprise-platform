FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm install
COPY . .
RUN npm run build

FROM caddy:2.11-alpine
RUN apk update && apk upgrade --no-cache && \
    apk add --no-cache busybox busybox-binsh ssl_client
COPY --from=build /app/dist /srv
COPY Caddyfile /etc/caddy/Caddyfile
EXPOSE 80
