# 博客文章 Agent 说明文档

本文档对应项目目录 [blog-agent/](blog-agent) 下的实现，目标是把“学习记录、开发问题、手写大纲、交给模型写正文”这套流程，整理成一个可以重复运行的 Docker 化博客生成 Agent。

## 目标

原始流程通常是：

1. 先收集博客素材，比如学习笔记、踩坑记录、调研结论。
2. 再手工整理大纲，决定文章结构和重点。
3. 最后把大纲交给模型，让它写出完整正文。

这个项目把上面的步骤固定成一个可执行服务，带来两个直接收益：

1. 不需要每次都重新写一遍博客生成要求。
2. 项目搭好后可以重复运行，适合长期积累笔记和批量产文。

## 目录结构

项目根目录建议使用如下结构：

```text
blog-agent/
├── app/
│   ├── main.py
│   └── .env
├── output/
├── Dockerfile
├── docker-compose.yml
└── requirements.txt
```

说明：

- `app/main.py` 是核心逻辑，负责调用 DeepSeek API，并把生成结果写入 `output/`。
- `app/.env` 放 API Key 和模型配置。
- `output/` 用来保存生成的博客文件，并映射到宿主机。
- `Dockerfile` 负责构建运行环境。
- `docker-compose.yml` 负责本地启动和挂载目录。
- `requirements.txt` 负责 Python 依赖。

## 技术选型

### 运行环境

- Docker：保证环境一致，避免 Python 依赖漂移。
- FastAPI：把 Agent 封装成 HTTP 服务，便于随时调用。
- LangChain：组织提示词、模型调用和生成流程。
- python-dotenv：加载 `.env` 配置。

### 模型分工

建议继续采用“两段式”方案：

| 用途     | 推荐模型                    | 作用                                           |
| -------- | --------------------------- | ---------------------------------------------- |
| 大纲规划 | `deepseek-ai/DeepSeek-R1`   | 负责梳理结构、拆解要点、生成可写作的大纲       |
| 正文撰写 | `deepseek-ai/DeepSeek-V3.2` | 负责把大纲扩写成流畅、自然、适合发布的中文博客 |

这个分工的好处是：R1 更擅长规划，V3.2 更擅长成文。这样可以避免一个模型同时负责“想”和“写”导致输出风格不稳定。

## 代码设计

当前实现放在 [blog-agent/app/main.py](blog-agent/app/main.py)。核心流程如下：

1. 读取环境变量，包括 API Key、模型名、输出目录、输入长度限制。
2. 先用 R1 根据原始笔记生成详细大纲。
3. 再把大纲和原始笔记一起交给 V3.2，生成完整博客正文。
4. 将生成内容保存到 `/app/output`，并返回 JSON 结果。

另外还提供了两个接口：

- `GET /health`：健康检查。
- `POST /generate_outline`：只生成大纲。
- `POST /generate_blog`：生成完整博客并落盘。

## 配置文件

### requirements.txt

当前最小依赖包含：

- `langchain`
- `langchain-openai`
- `langchain-core`
- `python-dotenv`
- `fastapi`
- `uvicorn[standard]`

这里额外加入了 `fastapi` 和 `uvicorn`，因为项目已经按推荐方案实现成 API 服务。如果你以后想改回纯脚本模式，可以再把它们去掉。

### Dockerfile

镜像使用轻量级 Python 3.11-slim，先安装依赖，再复制应用代码。这样构建速度和体积都比较合适，适合本地和小型部署。

### docker-compose.yml

Compose 负责三件事：

1. 读取 `app/.env` 里的环境变量。
2. 把 `app/` 挂载到容器内，方便你改代码后立即生效。
3. 把 `output/` 挂载到宿主机，保证生成的博客文件保留下来。

## 环境变量说明

`app/.env` 中当前使用的变量如下：

```env
DEEPSEEK_API_KEY=your_api_key_here
DEEPSEEK_BASE_URL=https://api.siliconflow.cn/v1
DEEPSEEK_MODEL=deepseek-ai/DeepSeek-V3.2
PLANNER_MODEL=deepseek-ai/DeepSeek-R1
MAX_INPUT_CHARS=12000
OUTPUT_DIR=/app/output
```

其中：

- `DEEPSEEK_API_KEY` 必填，替换成你自己的密钥。
- `DEEPSEEK_BASE_URL` 如果使用硅基流动，保持默认即可。
- `DEEPSEEK_MODEL` 是正文模型。
- `PLANNER_MODEL` 是大纲模型。
- `MAX_INPUT_CHARS` 用来防止单次输入过长。
- `OUTPUT_DIR` 是容器内输出目录。

## 本地运行方式

在项目根目录进入 `blog-agent/` 后执行：

```bash
docker-compose up --build
```

启动成功后，服务默认监听在：

- `http://localhost:8000`

你可以先访问健康检查接口：

```bash
curl http://localhost:8000/health
```

返回示例：

```json
{ "status": "ok" }
```

## 生成博客

### 只生成大纲

```bash
curl -X POST http://localhost:8000/generate_outline \
	-H "Content-Type: application/json" \
	-d "{\"raw_notes\":\"今天学习了 Docker Compose 的基础用法，重点是服务编排、挂载目录和环境变量注入。\"}"
```

### 生成完整博客

```bash
curl -X POST http://localhost:8000/generate_blog \
	-H "Content-Type: application/json" \
	-d "{\"raw_notes\":\"今天学习了 Docker Compose 的基础用法，重点是服务编排、挂载目录和环境变量注入。\",\"article_title\":\"Docker Compose 入门实践\"}"
```

返回结果包含：

- `title`：文章标题。
- `outline`：模型生成的大纲。
- `content`：完整博客正文。
- `output_path`：生成文件保存位置。

生成的 Markdown 文件会落到 `output/` 目录中，宿主机也能同步看到。

## 输入控制与异常处理

项目里已经加了两个最基本的保护：

1. 空输入直接拒绝，避免无效调用。
2. 输入长度超过 `MAX_INPUT_CHARS` 时返回 413，防止内容过长导致生成失败或成本失控。

如果后续你的笔记长度明显增加，可以把 `MAX_INPUT_CHARS` 调大，或者再加一层分块摘要流程。

## 推荐的后续增强

如果你想继续升级这个 Agent，建议按下面顺序做：

1. 增加文件上传接口，直接上传 Markdown、TXT 或日志文件。
2. 增加文章模板，比如“问题分析”“实战记录”“项目复盘”三种固定风格。
3. 增加摘要或分块处理，适配超长笔记。
4. 增加生成历史索引，方便检索过往文章。

## 当前实现总结

现在这个方案已经完成了一个最小可用的博客 Agent 闭环：

1. Docker 启动。
2. LangChain 编排。
3. DeepSeek 负责规划和写作。
4. 输出自动保存到宿主机。

如果你希望，我下一步可以继续把它补成“可直接提交的完整项目”，比如补充 README、示例请求数据和更完整的文章模板。
