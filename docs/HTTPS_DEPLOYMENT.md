# 农业平台 HTTPS 配置

2026-11-12，农业平台启用了独立地址 `https://agri.170-106-137-89.sslip.io`。域名由 sslip.io 提供 IP 解析，证书由 Let's Encrypt 签发；这不是自行购买和控制的域名，长期使用建议迁移到自己的域名。

服务器使用独立的 Nginx 虚拟主机，将 HTTPS 转发至本机 `127.0.0.1:8000`。配置见 `deploy/agri-https.conf`；现有其他站点保持各自的配置。农业平台域名的 80 端口用于证书验证和跳转到 HTTPS。

Certbot 的系统定时任务负责续期；`deploy/agri-nginx-renew` 在此证书更新后检查并重新加载 Nginx。已对农业证书执行模拟续期和部署钩子测试。当前证书有效期至 2027-02-10，具体时间以 `certbot certificates` 输出为准。

鸿蒙应用默认使用 HTTPS，会把旧的 `http://170.106.137.89` 配置升级为新地址，并继续使用原账号目录和演示订单目录。其他用户自行配置的服务地址不会被替换；旧账号凭证在新地址下核验，原历史会话中的旧服务地址在请求时会升级为 HTTPS。

**迁移限制：**原 IP 的 HTTP 站点仍可访问，以兼容旧版应用和服务器上已有服务。旧版客户端继续访问它时，账号和其他数据仍可能明文传输。待旧版客户端迁移完毕并确认其他站点需求后，应单独调整原 HTTP 入口。

## 运维检查

```sh
sudo nginx -t
sudo systemctl status nginx certbot.timer
sudo certbot certificates
sudo certbot renew --dry-run --cert-name agri.170-106-137-89.sslip.io --run-deploy-hooks --non-interactive --no-random-sleep-on-renew
curl --fail https://agri.170-106-137-89.sslip.io/health
```

校验证书时不要禁用证书校验。更换域名或服务器前，先确认 DNS、证书续期、客户端迁移和其他虚拟主机的影响，再备份配置并执行 `nginx -t`。
