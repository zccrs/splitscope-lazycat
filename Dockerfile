# Built on the router from prebuilt artifacts (dist/), so no npm install happens there.
FROM node:22-bookworm-slim
WORKDIR /app
ENV NODE_ENV=production \
    PORT=8686 \
    DATA_DIR=/app/data/cache \
    STATIC_DATA_DIR=/app/data \
    WEB_DIR=/app/web \
    HOST_FILES=/host \
    TIMEZONE=Asia/Shanghai
COPY dist/ /app/
# 关键：DATA_DIR（也是 bind 挂载目标）必须在镜像里预先存在。
# 懒猫平台不像 docker run -v 那样自动创建挂载目标，路径缺失会让容器起不来
# （症状：lpk 显示"安装成功"，但后端 502、应用打不开）。
RUN mkdir -p /app/data/cache && chmod 777 /app/data/cache
EXPOSE 8686
CMD ["node", "--no-warnings", "server.mjs"]
