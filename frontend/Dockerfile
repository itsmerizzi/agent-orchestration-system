FROM node:22-alpine

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .

# dev server; docker compose mounts ./frontend over /app for live reload
CMD ["npm", "run", "dev"]
