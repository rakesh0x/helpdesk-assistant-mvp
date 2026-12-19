# Next.js frontend. Used by the root docker-compose.yml; Vercel builds it on its own.
FROM node:22-slim

ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY . .
RUN npm run build

ENV NODE_ENV=production
EXPOSE 3000
# BACKEND_URL and HELPDESK_API_KEY are read at request time, so they come from compose, not the build.
CMD ["npx", "next", "start", "-H", "0.0.0.0", "-p", "3000"]
