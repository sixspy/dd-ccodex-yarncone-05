# 络筒染色纱批台（yarncone）

**所属领域**：应用开发 · 全栈  
**行业**：络筒染色纱批台  
**默认端口**：13611

## 架构要点

- **UI**：主从分栏（左侧纱批列表，右侧批详情 + **垂直染程时间线**），奶油色 + 青绿纺织主题。
- **后端包**：`backend/cones/`、`backend/vats/`、`backend/tension/`、`backend/outbound/`，各含 `service.py`。
- **核心 API**：`/api/cones`、`/api/cones/{id}`、`/api/cones/{id}/timeline`、`/api/vats/{vat}/start`、`/api/outbound/sign`。
- **登录**：`yarn01` / `yarn01`

## 本地开发

```bash
cd projects/34-yarncone
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn backend.main:app --reload --port 13611
```

浏览器打开 http://127.0.0.1:13815/

## Docker 一键起

```bash
docker compose up -d --build
```

访问 http://127.0.0.1:13815/

## 测试

```bash
pytest -q
```

## 种子数据

`fixtures/seed.json` 在库空时自动导入（冷启动可见多条纱批与染程事件）。

## 裁切口

见根目录 `CUTS.md` 与 `backend/pending_cuts/`（15 条空桩规则）。

## 班末张力落账（yarncone-05）

同一批号的两路张力必须按侧分别落账，唯一口径：

- **正式班末栏**只由「班末结算 + 同侧实读采样」落账；结算与实读读回走同一库内事务，空读则结算失败、正式行零增。
- 班末栏必须带实读采样时刻；无时刻的数不算实测；交班簿张力须与张力台当班最后一条同侧实读一致，对不上整格作废。
- **影子估读条**用于右路探头未恢复时的班长估算：只写 `tension_estimate_strip`（`state=shadow`），正式栏零改；实读到达时同事务原子升正（`state=promoted`），正式班末仍走唯一结算口径。
- 估读条与正式栏并存，看板/摘要不得把估算印成实测：估算标签恒为「估算（右路探针未恢复）」，实测标签为「实测」并带采样时刻。
- 只读账号 `viewer01 / viewer01` 可看班次页，不能写班末。

API：`POST /api/tension/shift-end`（写口）、`GET /api/tension/shift-end`（班末栏）、`GET /api/shift-board`（含 `shift_end` / `shift_end_rows`）。
并发压测脚本：`race_yc_f05_tension_blank.py --url http://127.0.0.1:13611`。