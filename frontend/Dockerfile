FROM node:22-alpine

WORKDIR /app

ENV NEXT_TELEMETRY_DISABLED=1

# 后端 API 地址在构建期注入 Next.js（NEXT_PUBLIC_* 运行时不可更改）
ARG NEXT_PUBLIC_API_BASE=http://localhost:8001/api/v1
ENV NEXT_PUBLIC_API_BASE=${NEXT_PUBLIC_API_BASE}

COPY package*.json ./
RUN npm ci

COPY . .

RUN npm run build

ENV NODE_ENV=production

# 非 root 运行
RUN chown -R node:node /app
USER node

EXPOSE 3000

CMD ["npm", "start"]
