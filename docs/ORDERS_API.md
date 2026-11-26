# 订单与模拟支付

所有接口均须携带当前用户的 Bearer 登录凭证，订单按用户隔离；响应禁止缓存。
保存位置为 `CHAT_DB_PATH` 同目录下的 `orders.sqlite3`，随服务启动自动初始化（独立于 MySQL 商品目录）。
订单为毕业设计测试数据，不会向微信、支付宝、供应商发送请求或扣款，也不会安排配送。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | /api/v1/orders | 当前用户订单 |
| POST | /api/v1/orders | 创建订单 |
| POST | /api/v1/orders/{id}/simulate-payment | 确认模拟支付 |
| POST | /api/v1/orders/{id}/cancel | 取消待支付订单 |

创建订单示例（金额单位为分）：

```json
{"requestId":"checkout-example","items":[{"productId":"hn-123","quantity":2}],"expectedTotalCents":2460}
```

服务端根据目录的单价、起批量、批数重新计算金额；客户端预期金额不一致时返回 409。
同一用户、同一 requestId 和请求内容重试时返回原订单。
模拟支付的请求体为 `{"method":"wechat"}` 或 `{"method":"alipay"}`。
成功后保存支付方式、以 sim- 开头的模拟流水号和支付时间，同一方式的重复确认返回原流水。
待支付订单可取消；已支付和已取消订单均不允许再次改变状态。
旧版本的本机演示订单文件不迁移、不删除。

部署时仅需更新 API/main.py、API/middleware.py、API/routes/orders.py、Shop/orders.py。
重启 rear-end.service 后检查 /health 及 /openapi.json 是否包含订单接口。
正常运维备份中应包含 orders.sqlite3（使用 SQLite 一致性备份）。
