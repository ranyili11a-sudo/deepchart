# DeepChart — 修正版产品设计文档

> **核心教训**：AI 不能稳定输出 ECharts 配置（JSON 无法承载 JS 函数），Docker 沙箱在并发下是灾难，功能贪多是最大敌人。
> **修正原则**：AI 描述"画什么"，前端负责"怎么画"。AI 描述"算什么"，后端预置函数执行"怎么算"。

---

## 1. 核心架构修正

### 1.1 致命问题回顾

| 原方案错误 | 根因 | 修正 |
|-----------|------|------|
| AI → ECharts JSON | JSON 不能存 `formatter: function(){}`，`json.loads()` 必崩 | **AI → Chart Spec（纯数据）→ 前端模板 → ECharts** |
| Docker Sandbox | 冷启动 1-3s × 20 并发 = OOM | **砍掉。用后端预置 pandas 函数 + Function Calling** |
| 成本 $460/月 | 漏算基础设施，高估转化率 | **真实 $76/月，2% 转化，760 用户盈亏平衡** |
| v2/v3 功能堆叠 | MVP 未验证就规划企业功能 | **MVP 只做一件事：CSV → 提问 → 一张不报错的图表** |

### 1.2 修正后的核心架构

```
用户上传 CSV
    │
    ▼
后端 pandas 解析 → 存 schema + 前 50 行 + 列统计
    │
    ▼
用户输入问题（中文/英文）
    │
    ▼
DeepSeek API + Function Calling
    │
    ├── 需要计算 → 调用预置安全函数（aggregate / filter / sort / groupby...）
    │               后端执行纯 pandas，非任意代码，无注入风险
    │
    └── 输出 Chart Spec（纯数据 JSON，不含任何函数）
         │
         ▼
┌─────────────────────────────────────────────────┐
│           Chart Spec（中间抽象层）               │
│  {                                              │
│    "chart_type": "bar",                         │
│    "title": "各地区销售额",                      │
│    "categories": ["华东","华北","华南"],         │
│    "series": [{                                 │
│      "name": "销售额",                           │
│      "values": [152000, 98000, 76000]           │
│    }],                                          │
│    "highlight": {"field": "华东"}               │
│  }                                              │
└─────────────────────────────────────────────────┘
         │
         ▼
┌─────────────────────────────────────────────────┐
│         前端模板引擎（ChartSpecRenderer）         │
│  · formatter 函数 → 模板内置，不靠 AI 生成       │
│  · tooltip / legend / 动画 → 模板统一控制        │
│  · 颜色 / 字号 / 间距 → 设计规范硬编码           │
│  · 真正输出：完整 ECharts Option                 │
└─────────────────────────────────────────────────┘
         │
         ▼
    ECharts 渲染图表（稳定、不报错、好看）
```

### 1.3 Chart Spec 完整定义

这是整个系统的核心接口。AI 只能输出这个结构，前端只能消费这个结构。

```typescript
// TypeScript 定义（前后端共享约束）
interface ChartSpec {
  chart_type: "bar" | "line" | "pie" | "scatter" | "area" | "mixed";
  title: string;
  categories?: (string | number)[];     // X 轴类别
  series: ChartSeries[];
  sort?: "asc" | "desc" | "none";       // 排序策略
  highlight?: { field: string; reason?: string };  // 高亮标注
  top_n?: number;                       // 只显示前 N 条
  x_label?: string;
  y_label?: string;
}

interface ChartSeries {
  name: string;
  values: (number | null)[];
  type?: "bar" | "line" | "area";       // 混合图时用
  color?: string;
}
```

**为什么这个结构安全：**
- 全标量值（string / number / boolean / array），零函数
- JSON 解析永远不会失败
- 前端拿到后，用预置模板补全所有 ECharts 复杂配置

---

## 2. 技术架构

### 2.1 技术栈

| 层 | 技术 | 说明 |
|---|------|------|
| 前端 | Next.js 14 + TypeScript + Tailwind + shadcn/ui | SSR 利于 SEO |
| 图表渲染 | Apache ECharts 5 | 前端模板引擎驱动 |
| 后端 | Python FastAPI | 异步高性能 |
| 数据处理 | pandas + numpy | 后端安全封装 |
| 大文件查询 | DuckDB（可选，v2） | MVP 阶段可不用 |
| AI | DeepSeek V3 API + Function Calling | ¥1/百万 tokens |
| 数据库 | PostgreSQL 16 + SQLAlchemy 2.0 | JSONB 存 Chart Spec |
| 缓存 | Redis 7 | 会话 + 限流 |
| 存储 | Cloudflare R2 或本地文件系统 | 存原始 CSV |
| 部署 | Docker Compose (dev) / 单台 VPS (prod) | 简单至上 |

### 2.2 不用的技术（明确砍掉）

| 砍掉 | 原因 |
|------|------|
| Docker Sandbox | 并发灾难，MVP 不需要 |
| Celery | 同步 CSV 解析够快（pandas 秒级），不必引入消息队列 |
| PaddleOCR | v2 再说，MVP 只做 CSV/Excel |
| pdfplumber | v2 再说 |
| K8s | 单台 VPS 足够，1000 日活再说 |

---

## 3. 后端安全函数设计

### 3.1 DeepSeek Function Calling 定义

AI 不能写代码，只能调用这些预置函数。每个函数都是后端精心封装的 pandas 操作。

```python
AI_FUNCTIONS = [
    {
        "name": "aggregate",
        "description": "对数据集进行分组聚合，如按地区汇总销售额",
        "parameters": {
            "group_by": "列名字符串",
            "agg_col": "要聚合的数值列",
            "agg_func": "sum|mean|count|min|max|median|std"
        }
    },
    {
        "name": "filter",
        "description": "按条件过滤数据行",
        "parameters": {
            "column": "列名",
            "operator": ">|<|>=|<=|==|!=",
            "value": "阈值（数字或字符串）"
        }
    },
    {
        "name": "sort",
        "description": "按指定列排序",
        "parameters": {
            "by": "列名",
            "direction": "asc|desc",
            "limit": "返回前 N 条（可选）"
        }
    },
    {
        "name": "describe",
        "description": "获取数据集的统计摘要（分布、分位数、异常值等）",
        "parameters": {
            "column": "列名（可选，不填则全表）"
        }
    },
    {
        "name": "time_series",
        "description": "按时间列聚合，如按月汇总",
        "parameters": {
            "time_col": "日期列名",
            "freq": "D|W|M|Q|Y（日/周/月/季/年）",
            "agg_col": "要聚合的数值列",
            "agg_func": "sum|mean|count"
        }
    },
    {
        "name": "compare",
        "description": "对比两个维度的数值，如不同产品在不同区域的销售对比",
        "parameters": {
            "row_dim": "行维度列名",
            "col_dim": "列维度列名",
            "agg_col": "要聚合的数值列",
            "agg_func": "sum|mean"
        }
    }
]
```

### 3.2 后端执行流程

```python
# ai_service.py 核心逻辑
async def process_query(dataset, question: str, language: str) -> QueryResult:
    # 1. 首轮 DeepSeek 调用：决定需要哪些计算
    response = await deepseek.chat(
        model="deepseek-chat",
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_context(dataset, question)}
        ],
        functions=AI_FUNCTIONS,
        function_call="auto"
    )

    # 2. 如果 AI 要调函数 → 后端执行
    if response.function_call:
        func_name = response.function_call.name
        func_args = json.loads(response.function_call.arguments)
        result = await execute_safe_function(dataset.id, func_name, func_args)

        # 3. 二轮 DeepSeek 调用：基于计算结果生成 Chart Spec
        response = await deepseek.chat(
            model="deepseek-chat",
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_context(dataset, question)},
                response.assistant_message,
                {"role": "function", "name": func_name, "content": json.dumps(result)}
            ],
            response_format={"type": "json_object"}
        )

    # 4. 解析 Chart Spec（带 Pydantic 强校验）
    chart_spec = parse_chart_spec(response.content)
    return chart_spec
```

### 3.3 安全函数实现示例

```python
async def execute_safe_function(dataset_id: str, func_name: str, args: dict):
    df = load_dataset_df(dataset_id)  # 从存储/缓存加载 DataFrame

    if func_name == "aggregate":
        result = df.groupby(args["group_by"])[args["agg_col"]].agg(args["agg_func"])
        return result.to_dict()

    elif func_name == "filter":
        op_map = {">": "gt", "<": "lt", ">=": "ge", "<=": "le", "==": "eq", "!=": "ne"}
        result = df[df[args["column"]].__getattribute__(op_map[args["operator"]])(args["value"])]
        return result.head(100).to_dict(orient="records")

    elif func_name == "time_series":
        df[args["time_col"]] = pd.to_datetime(df[args["time_col"]])
        result = df.set_index(args["time_col"]).resample(args["freq"])[args["agg_col"]].agg(args["agg_func"])
        return result.to_dict()
```

**关键安全属性：**
- 不执行任何 AI 生成的代码
- 用户输入只作为参数值传入预置函数，不做字符串拼接
- 所有 pandas 操作在已知函数集内，无注入面

---

## 4. 前端 Chart Spec 渲染器

### 4.1 架构

```
ChartSpec JSON → ChartSpecRenderer → 完整 ECharts Option → ECharts 实例
```

### 4.2 渲染器核心逻辑

```typescript
// components/charts/ChartSpecRenderer.tsx

function renderBarChart(spec: ChartSpec): EChartsOption {
  const sorted = applySort(spec.categories!, spec.series, spec.sort);
  const isHorizontal = spec.categories![0] && typeof spec.categories![0] === 'string'
    && spec.categories![0].length > 5;  // 长文本自动横向

  return {
    title: { text: spec.title, left: 'center', textStyle: { fontSize: 16 } },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (params: any) => {
        const p = params[0];
        const highlighted = spec.highlight?.field === p.name;
        return `${highlighted ? '⭐ ' : ''}${p.name}<br/>
                <b>${p.seriesName}: ${p.value.toLocaleString()}</b>`;
      }
    },
    grid: { left: '3%', right: '15%', bottom: '3%', containLabel: true },
    xAxis: isHorizontal ? { type: 'value' } : {
      type: 'category',
      data: sorted.categories,
      axisLabel: { rotate: sorted.categories.length > 8 ? 45 : 0 }
    },
    yAxis: isHorizontal ? { type: 'category', data: sorted.categories } : { type: 'value' },
    series: sorted.series.map((s, i) => ({
      name: s.name,
      type: 'bar',
      data: s.values.map((v, j) => ({
        value: v,
        itemStyle: spec.highlight?.field === sorted.categories[j]
          ? { color: '#f59e0b', borderRadius: [4,4,0,0] }
          : { borderRadius: [4,4,0,0] }
      }))
    })),
    color: ['#6366f1', '#8b5cf6', '#22c55e', '#f97316', '#06b6d4'],
    animation: true,
    animationDuration: 800
  };
}

// 入口：根据 chart_type 分发
export function renderChartSpec(spec: ChartSpec): EChartsOption {
  switch (spec.chart_type) {
    case 'bar': return renderBarChart(spec);
    case 'line': return renderLineChart(spec);
    case 'pie': return renderPieChart(spec);
    case 'scatter': return renderScatterChart(spec);
    case 'area': return renderAreaChart(spec);
    case 'mixed': return renderMixedChart(spec);
    default: return renderBarChart(spec);
  }
}
```

### 4.3 前端预设保证的东西

| 项目 | 谁控制 | 说明 |
|------|--------|------|
| 颜色方案 | **前端** | 品牌色板，AI 不能改 |
| formatter 函数 | **前端** | tooltip、标签格式、千分位、百分比 |
| 动画 | **前端** | 统一时长和缓动曲线 |
| 字号/间距 | **前端** | Tailwind 设计规范 |
| 响应式 | **前端** | 窗口 resize 自动适配 |
| 暗色模式 | **前端** | CSS 变量切换 |
| 排序 | **前端/后端** | `spec.sort` 控制 |
| 高亮 | **AI 建议** | `spec.highlight` 指定，前端实现样式 |

---

## 5. 真实成本核算

### 5.1 月度运营成本

| 项目 | 方案 | 月费 |
|------|------|------|
| 后端服务器 | 阿里云 ECS 2C4G 1Mbps 国内 | ¥200 ≈ **$28** |
| 数据库 | Supabase 免费层 (500MB) | **$0** |
| Redis | Upstash 免费层 (256MB) | **$0** |
| 前端部署 | Vercel 免费层 (100GB) | **$0** |
| 文件存储 | Cloudflare R2 (10GB) | **$0.15** |
| 域名 | .io 域名 | **$3/月** |
| DeepSeek API | 100 DAU × 人均 5 查询 × 8000 tokens × ¥1/百万 | **≈$45** |
| **合计** | | **≈$76/月** |

### 5.2 盈亏平衡

```
转化率 2%（海外 AI 工具行业均值）:
  $76 ÷ ($5 × 2%) = 760 免费注册用户 → 盈亏平衡

真实路径：
  M1-M3: 0-500 用户，纯投入 ~$76/月（个人能扛）
  M4-M6: 500-1000 用户，可能盈亏平衡
  M6+:   SEO 起量后开始盈利
```

### 5.3 定价策略

| 方案 | 价格 | 内容 |
|------|------|------|
| Free | $0 | 500 查询/月，10MB/文件，3 个数据集 |
| Pro | $5/月 | 2000 查询，100MB/文件，20 个数据集，PNG 导出 |

MVP 只有两档，Team/Enterprise 等有真实需求再加。

---

## 6. MVP 范围（严格裁剪版）

### 6.1 唯一目标

> **拖入一个 CSV，用中文提问，看到一张正确、不报错、能看的图表。**

### 6.2 四周计划

| 周 | 做什么 | 不做什么 |
|----|--------|---------|
| **W1** | Docker Compose 环境 + Next.js 骨架 + FastAPI 骨架 + PostgreSQL + 注册/登录 | 不做 UI 美化，不做多语言 |
| **W2** | CSV/Excel 上传 + pandas 解析 + 数据预览表格 + 列统计 | 不做 PDF，不做 JSON，不做超 10MB 文件 |
| **W3** | DeepSeek 集成 + Function Calling + Chart Spec 输出 + 前端 Bar/Line/Pie 模板 | 不做混合图，不做多轮对话 |
| **W4** | 图表打磨（模板调好看） + 用量限制 + 部署上线 + 朋友内测 | 不做导出，不做分享 |

### 6.3 明确砍掉（v2 再说）

- PDF / 图片 OCR
- 数据库直连
- 主动洞察
- 图表分享链接
- 团队协作
- REST API / SDK
- 企业 SSO
- 多轮对话
- PNG 导出
- 深色模式
- 多语言（英文界面等有用户反馈再加）

### 6.4 W5 做什么（关键）

```
不做新功能。只做：
  1. 准备 20 个不同类型的真实 CSV（销售/用户分析/财务/日志...）
  2. 对每个 CSV 提 3 个问题 → 检查图表是否正确、是否崩溃
  3. 修所有 bug
  4. 发给 10 个人试用 → 记录困惑和报错
```

### 6.5 v2 触发条件（不是时间节点）

| 功能 | 触发条件 |
|------|---------|
| PNG 导出 | 3 个用户主动要求 |
| 英文界面 | 有非中文用户注册 |
| 分享链接 | 5 个用户截图发给别人 |
| PDF 上传 | 10 个用户问"能传 PDF 吗" |
| 大文件支持 | 有人上传超过 10MB 的文件报错 |

---

## 7. AI Pipeline 详细设计

### 7.1 System Prompt

```python
SYSTEM_PROMPT = """You are DeepChart AI, a professional data analyst. Your job is to understand the user's question, perform necessary analysis using the provided functions, and generate a visualization specification.

## Your Workflow
1. Read the dataset schema and sample data
2. Understand the user's question
3. If analysis computation is needed, call the appropriate functions
4. After getting computation results, output a Chart Spec JSON

## Chart Spec Format
You MUST output this exact JSON structure (no other fields):

{
  "analysis": "Your analysis in the user's language (Markdown). Include specific numbers, percentages, comparisons. Be concise but insightful.",
  "chart": {
    "chart_type": "bar|line|pie|scatter|area",
    "title": "Clear, descriptive title",
    "categories": ["cat1", "cat2", ...],
    "series": [
      {
        "name": "Series name",
        "values": [123, 456, ...]
      }
    ],
    "sort": "desc|asc|none",
    "highlight": {"field": "category to highlight", "reason": "why"},
    "top_n": 10,
    "x_label": "X axis label",
    "y_label": "Y axis label"
  }
}

## Rules
- categories: X-axis labels. For time series, use dates. For categorical, use sorted category names.
- series.values: MUST be numbers (not strings). Use null for missing values.
- For pie charts: one series, categories are labels, values are sizes. Use top 6 slices + "其他" for the rest.
- For line charts: categories should be time-ordered (not sorted by value).
- sort: "desc" means largest first (for bar/pie). Do NOT sort time series.
- highlight: point out the most interesting data point (highest/lowest/anomaly).
- top_n: limit to this many categories (useful for "top 10" type questions).
- chart_type selection:
  - bar: comparisons, rankings
  - line: time trends
  - pie: composition/percentage (max 8 slices)
  - scatter: correlation between two variables
  - area: volume over time

## Language
Respond in the same language as the user's question."""
```

### 7.2 用户消息构建

```python
def build_context(dataset, question: str) -> str:
    cols = []
    for c in dataset.columns:
        s = c.get("stats", {})
        stats = f" [range: {s.get('min')}–{s.get('max')}]" if s else ""
        cols.append(f"  {c['name']} ({c['type']}){stats}")

    sample = dataset.sample_data[:50]  # 只给前 50 行，节约 tokens
    sample_json = json.dumps(sample, ensure_ascii=False)

    return f"""## Dataset: {dataset.name}
Rows: {dataset.row_count} | Columns: {dataset.column_count}

### Columns:
{chr(10).join(cols)}

### Sample (50/{dataset.row_count} rows):
{sample_json}

### Question:
{question}"""
```

### 7.3 带校验的 Chart Spec 解析

```python
from pydantic import BaseModel, Field, validator

class ChartSeries(BaseModel):
    name: str
    values: list[float | None]

class Highlight(BaseModel):
    field: str
    reason: str = ""

class ChartSpecItem(BaseModel):
    chart_type: str = Field(..., pattern="^(bar|line|pie|scatter|area)$")
    title: str = Field(..., max_length=200)
    categories: list[str | float] = []
    series: list[ChartSeries]
    sort: str = Field(default="none", pattern="^(asc|desc|none)$")
    highlight: Highlight | None = None
    top_n: int | None = Field(default=None, ge=1, le=50)
    x_label: str = ""
    y_label: str = ""

    @validator("series")
    def series_not_empty(cls, v):
        if not v:
            raise ValueError("at least one series required")
        return v

class ChartResponse(BaseModel):
    analysis: str
    chart: ChartSpecItem
```

---

## 8. 数据库设计（精简版）

```sql
-- 用户
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    name VARCHAR(100),
    plan VARCHAR(20) DEFAULT 'free',
    queries_used INTEGER DEFAULT 0,
    queries_limit INTEGER DEFAULT 500,
    created_at TIMESTAMP DEFAULT NOW()
);

-- 数据集
CREATE TABLE datasets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    file_type VARCHAR(20) NOT NULL,       -- csv, xlsx
    file_size BIGINT,
    row_count INTEGER,
    column_count INTEGER,
    columns JSONB NOT NULL DEFAULT '[]',
    sample_data JSONB NOT NULL DEFAULT '[]',  -- 前 50 行
    storage_path VARCHAR(500),
    status VARCHAR(20) DEFAULT 'ready',
    created_at TIMESTAMP DEFAULT NOW()
);

-- 查询历史
CREATE TABLE queries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    dataset_id UUID REFERENCES datasets(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    response JSONB NOT NULL,              -- {analysis, chart: ChartSpec}
    tokens_used INTEGER,
    created_at TIMESTAMP DEFAULT NOW()
);
```

只有 3 张核心表。charts 表不需要了 — 图表直接从 query 的 response JSONB 渲染。

---

## 9. API 设计（精简版）

```
# 认证
POST   /api/v1/auth/register          { email, password, name? }
POST   /api/v1/auth/login             { email, password }

# 数据集
POST   /api/v1/datasets/upload        multipart { file }  (CSV/XLSX, max 10MB)
GET    /api/v1/datasets               列表
GET    /api/v1/datasets/{id}          详情 + sample_data + columns
DELETE /api/v1/datasets/{id}

# 查询（核心）
POST   /api/v1/datasets/{id}/query    { question, language? }
GET    /api/v1/datasets/{id}/queries  查询历史

# 用户
GET    /api/v1/users/me               当前用户信息 + 用量
```

8 个端点。够用了。

---

## 10. 项目结构

```
deepchart/
├── frontend/                          # Next.js 14
│   ├── src/
│   │   ├── app/
│   │   │   ├── page.tsx               # Landing
│   │   │   ├── login/page.tsx
│   │   │   ├── register/page.tsx
│   │   │   ├── dashboard/page.tsx     # 数据集列表
│   │   │   ├── upload/page.tsx        # 上传页
│   │   │   └── dataset/
│   │   │       └── [id]/page.tsx      # 数据预览 + AI 查询
│   │   ├── components/
│   │   │   ├── ui/                    # shadcn/ui
│   │   │   ├── charts/
│   │   │   │   ├── ChartSpecRenderer.tsx  # ★ 核心渲染器
│   │   │   │   └── templates/             # 各图表类型模板
│   │   │   │       ├── bar.ts
│   │   │   │       ├── line.ts
│   │   │   │       ├── pie.ts
│   │   │   │       ├── scatter.ts
│   │   │   │       └── area.ts
│   │   │   ├── upload/FileDropzone.tsx
│   │   │   ├── dataset/DataTable.tsx
│   │   │   └── query/
│   │   │       ├── QueryInput.tsx
│   │   │       └── QueryResult.tsx
│   │   └── lib/
│   │       ├── api.ts                 # fetch 封装
│   │       └── auth.ts               # JWT 管理
│   └── package.json
│
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── api/v1/
│   │   │   ├── auth.py
│   │   │   ├── datasets.py
│   │   │   └── queries.py
│   │   ├── services/
│   │   │   ├── parser_service.py      # pandas 解析
│   │   │   ├── ai_service.py          # DeepSeek + Function Calling
│   │   │   ├── safe_functions.py      # ★ 预置安全函数集
│   │   │   └── chart_spec.py          # Chart Spec 校验
│   │   ├── models/
│   │   └── schemas/
│   └── requirements.txt
│
├── docker-compose.yml
├── .env.example
├── .gitignore
└── README.md
```

---

## 11. 开发顺序

```
W1: docker-compose + Next.js 空壳 + FastAPI 空壳 + DB 表 + 注册登录
W2: CSV上传 + pandas解析 + 前端 DataTable + 列统计
W3: DeepSeek 接入 + 3个安全函数 + Chart Spec 输出 + 前端 Bar 模板
W4: Line/Pie 模板 + 调样式 + 用量限制 + 部署
W5: 20个CSV测试 → 修bug → 内测
```

每个阶段产出必须可演示，不可跳过。

---

## 12. 技术风险与应对

| 风险 | 概率 | 应对 |
|------|------|------|
| DeepSeek 输出 Chart Spec 格式不稳定 | 中 | Pydantic 强校验 + 解析失败时重试一次 + 降级到 raw table |
| Function Calling 选错函数 | 中 | 函数名写够清晰，description 写够详细 |
| 大 CSV (100MB+) pandas 内存炸 | 低（MVP 限 10MB） | 限制文件大小 + 只读前 10000 行 |
| DeepSeek API 服务中断 | 低 | 错误提示友好 + 备选模型切换方案 |
# DeepChart
## Updated via Graphite
