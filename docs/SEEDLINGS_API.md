# 种苗资料接口

`GET /api/v1/seedlings/catalog` 返回采集时间、数据来源、品种分类、商品列表及苗场列表。商品照片通过响应中的 `/api/v1/seedlings/images/{id}.jpg` 获取；来源链接分别指向惠农网商品或店铺。

目前数据保存在 `Seedlings/data/catalog.json`，图片保存在 `Seedlings/data/images/`；是 2026-11-11 采集的静态快照，并非实时接口。维护人员更新目录及对应图片后，新的读取请求即可获取更新。原始报价及图片溯源记录见前端项目 `tools/seedling-source-records.json` 和 `tools/SEEDLING_DATA.md`。来源店铺报价与起批量按采集时的列表数据展示，实际供货及价格请以原始商品页面为准。
