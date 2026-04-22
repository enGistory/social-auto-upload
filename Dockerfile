# Social Auto Upload Dockerfile - 有头模式 (Xvfb)
# 使用虚拟显示器支持有头浏览器登录

# ── Stage 0: Frontend Builder ────────────────────────────────────────────────
FROM node:22-slim AS frontend-builder

WORKDIR /app
RUN npm config set registry https://registry.npmmirror.com

COPY sau_frontend/package*.json ./
RUN npm install

COPY sau_frontend .
ENV NODE_ENV=production
RUN sed -i 's#\${baseUrl}##g' /app/src/views/AccountManagement.vue 2>/dev/null || true
RUN npm run build

# ── Stage 1: Python Runtime + Xvfb ────────────────────────────────────────────
FROM python:3.12-slim-bookworm

ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
ENV DEBIAN_FRONTEND=noninteractive
ENV PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
ENV DISPLAY=:99

WORKDIR /app

# 安装系统依赖 + Xvfb 虚拟显示器
RUN sed -i 's@http://deb.debian.org@http://mirrors.aliyun.com@g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
    curl \
    unzip \
    xvfb \
    libnss3 libnspr4 libdbus-1-3 libatk1.0-0 libatk-bridge2.0-0 \
    libatspi2.0-0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 \
    libgbm1 libxkbcommon0 libasound2 libgl1 libglib2.0-0 \
    libsm6 libxext6 libxrender1 libpango-1.0-0 libcairo2 libcups2 \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*

# 安装 Python 依赖 - 使用缓存挂载
COPY requirements.txt .
RUN pip install -r requirements.txt

# 手动复制预下载的 Chrome Headless Shell
# 文件来源: https://cdn.playwright.dev/builds/cft/145.0.7632.6/linux64/chrome-headless-shell-linux64.zip
COPY chrome-headless-shell-linux64.zip /tmp/
RUN unzip /tmp/chrome-headless-shell-linux64.zip -d ${PLAYWRIGHT_BROWSERS_PATH} \
    && chmod +x ${PLAYWRIGHT_BROWSERS_PATH}/chrome-headless-shell-linux64/chrome-headless-shell \
    && rm /tmp/chrome-headless-shell-linux64.zip

# 复制应用代码
COPY . .

# 复制前端构建产物
COPY --from=frontend-builder /app/dist/index.html /app/
COPY --from=frontend-builder /app/dist/assets /app/assets/

# 初始化并配置 Docker 环境的 Chrome Headless Shell 路径
RUN cp conf.example.py conf.py \
    && sed -i 's|LOCAL_CHROME_PATH = ""|LOCAL_CHROME_PATH = "/opt/playwright/chrome-headless-shell-linux64/chrome-headless-shell"|' conf.py
RUN mkdir -p /app/videoFile /app/cookiesFile /app/data /app/qrcodes /app/logs

COPY mcp-server/start.sh /app/start.sh
RUN chmod +x /app/start.sh

EXPOSE 5409 8000

CMD ["/app/start.sh"]