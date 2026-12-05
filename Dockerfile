FROM node:24-alpine

WORKDIR /app

ENV HOST=0.0.0.0 \
    PORT=8000

COPY package.json server.js setup.js start.sh \
     index.html app.js theme.js style.css \
     .env.example README.md ./

RUN chmod +x start.sh \
    && chown -R node:node /app
USER node

EXPOSE 8000

CMD ["node", "server.js"]
