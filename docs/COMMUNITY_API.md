# 农友圈接口

农友圈动态默认公开可见；登录用户可以发布文字和最多 3 张照片、点赞、评论及删除自己的动态。图片接收 JPEG、PNG 和 WebP，单张原始上传文件最大 3 MB，服务端重新编码并去除原始图片元数据。登录与权限沿用现有账号；用户只能删除自己的动态。

- `GET /api/v1/community/posts?limit=20&before=...`：按时间倒序浏览，`next_cursor` 用于加载更多；可匿名读取。
- `POST /api/v1/community/posts`：登录后以 multipart 提交 `content` 和可重复的 `images` 图片字段。
- `DELETE /api/v1/community/posts/{id}`：删除本人动态。
- `PUT` / `DELETE /api/v1/community/posts/{id}/like`：点赞或取消点赞。
- `GET` / `POST /api/v1/community/posts/{id}/comments`：查看或添加评论。
- `GET /api/v1/community/images/{id}.jpg`：读取公开动态中的图片。

动态、评论和点赞存储于 `CHAT_DB_PATH` 同级的 `community/community.sqlite3`，图片存储于该目录的 `photos/`。服务启动时创建目录和表，不修改已有 MySQL 表。搬迁或备份时应同时备份 SQLite 数据库及图片目录，并使用 SQLite 的在线备份机制或先停止服务，以免遗漏 WAL 中的数据。
