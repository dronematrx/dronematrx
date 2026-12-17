# Documentation site: docker compose --profile docs up -d --build docs
FROM node:22-alpine AS build
WORKDIR /site
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /site/build /usr/share/nginx/html
