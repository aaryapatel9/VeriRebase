FROM node:24-slim
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
ENV API_URL=http://api:8000
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run build
CMD ["npm","start"]
