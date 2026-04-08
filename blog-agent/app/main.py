from __future__ import annotations

import os
import re
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

load_dotenv(dotenv_path=Path(__file__).with_name(".env"))

app = FastAPI(title="Blog Agent", version="1.0.0")

logger = logging.getLogger("blog-agent")
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.siliconflow.cn/v1")
WRITER_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-ai/DeepSeek-V3.2")
PLANNER_MODEL = os.getenv("PLANNER_MODEL", "deepseek-ai/DeepSeek-R1")
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "/app/output"))
MAX_INPUT_CHARS = int(os.getenv("MAX_INPUT_CHARS", "12000"))
MODEL_TIMEOUT_SECONDS = int(os.getenv("MODEL_TIMEOUT_SECONDS", "180"))

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


class BlogRequest(BaseModel):
    raw_notes: str = Field(..., description="原始笔记、学习记录或问题总结")
    article_title: str | None = Field(default=None, description="可选的文章标题")


class BlogResponse(BaseModel):
    title: str
    outline: str
    content: str
    output_path: str


def build_llm(model_name: str, temperature: float) -> ChatOpenAI:
    if not DEEPSEEK_API_KEY:
        raise RuntimeError("DEEPSEEK_API_KEY is not configured")

    return ChatOpenAI(
        api_key=DEEPSEEK_API_KEY,
        base_url=DEEPSEEK_BASE_URL,
        model=model_name,
        temperature=temperature,
        max_retries=2,
        timeout=MODEL_TIMEOUT_SECONDS,
    )


def validate_notes(raw_notes: str) -> None:
    if not raw_notes.strip():
        raise HTTPException(status_code=400, detail="raw_notes 不能为空")
    if len(raw_notes) > MAX_INPUT_CHARS:
        raise HTTPException(
            status_code=413,
            detail=f"输入内容过长，当前限制为 {MAX_INPUT_CHARS} 个字符",
        )


def sanitize_filename(value: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", value.strip())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    return cleaned[:80] or "blog-article"


def build_outline_chain() -> Any:
    planner_llm = build_llm(PLANNER_MODEL, temperature=0.2)
    planner_prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "你是资深技术博客编辑。你的任务是把用户的原始笔记整理成适合发布的中文文章大纲。"
                "只输出大纲，不要输出思考过程。",
            ),
            (
                "human",
                "请基于以下笔记生成一份详细大纲，要求包含：\n"
                "1. 文章标题建议\n"
                "2. 适合的读者\n"
                "3. 正文分节大纲\n"
                "4. 每节要点\n"
                "5. 可补充的代码、案例或注意事项\n\n"
                "笔记内容：\n{raw_notes}",
            ),
        ]
    )
    return planner_prompt | planner_llm | StrOutputParser()


def build_writer_chain() -> Any:
    writer_llm = build_llm(WRITER_MODEL, temperature=0.4)
    writer_prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "你是专业中文技术写作者。你会根据用户笔记和文章大纲写出一篇完整、自然、可发布的博客。"
                "不要输出思考过程，不要保留模板痕迹。",
            ),
            (
                "human",
                "请根据下面的大纲和原始笔记，输出完整博客正文。\n"
                "要求：\n"
                "1. 使用清晰的 Markdown 结构\n"
                "2. 语言自然，偏技术博客风格\n"
                "3. 保留关键代码片段或伪代码\n"
                "4. 如果原始笔记信息不足，主动补充合理解释，但不要编造具体事实\n"
                "5. 结尾给出总结或实践建议\n\n"
                "文章标题：{article_title}\n\n"
                "文章大纲：\n{outline}\n\n"
                "原始笔记：\n{raw_notes}",
            ),
        ]
    )
    return writer_prompt | writer_llm | StrOutputParser()


outline_chain = build_outline_chain()
writer_chain = build_writer_chain()


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/generate_blog", response_model=BlogResponse)
def generate_blog(request: BlogRequest) -> BlogResponse:
    validate_notes(request.raw_notes)

    request_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
    logger.info(
        "generate_blog started request_id=%s input_chars=%s planner_model=%s writer_model=%s",
        request_id,
        len(request.raw_notes),
        PLANNER_MODEL,
        WRITER_MODEL,
    )

    try:
        outline_started_at = datetime.now()
        generated_outline = outline_chain.invoke({"raw_notes": request.raw_notes})
        logger.info(
            "outline generated request_id=%s elapsed_ms=%s",
            request_id,
            int((datetime.now() - outline_started_at).total_seconds() * 1000),
        )

        article_title = request.article_title or _extract_title_from_outline(generated_outline)

        writer_started_at = datetime.now()
        content = writer_chain.invoke(
            {
                "article_title": article_title,
                "outline": generated_outline,
                "raw_notes": request.raw_notes,
            }
        )
        logger.info(
            "content generated request_id=%s elapsed_ms=%s title=%s",
            request_id,
            int((datetime.now() - writer_started_at).total_seconds() * 1000),
            article_title,
        )
    except Exception as exc:
        logger.exception("blog generation failed request_id=%s error=%s", request_id, exc)
        message = str(exc).lower()
        if "timed out" in message or "timeout" in message:
            raise HTTPException(
                status_code=504,
                detail=(
                    f"模型请求超时，当前超时时间为 {MODEL_TIMEOUT_SECONDS} 秒。"
                    "请尝试缩短输入内容、提升 MODEL_TIMEOUT_SECONDS，或检查 DeepSeek/SiliconFlow 网络状态。"
                ),
            ) from exc
        raise HTTPException(status_code=500, detail="博客生成失败，请查看容器日志定位原因") from exc

    file_name = sanitize_filename(article_title)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output_path = OUTPUT_DIR / f"{timestamp}-{file_name}.md"
    output_path.write_text(content, encoding="utf-8")
    logger.info("blog saved request_id=%s output_path=%s", request_id, output_path)

    return BlogResponse(
        title=article_title,
        outline=generated_outline,
        content=content,
        output_path=str(output_path),
    )


def _extract_title_from_outline(outline_text: str) -> str:
    for line in outline_text.splitlines():
        cleaned = line.strip().lstrip("#").strip()
        if cleaned and len(cleaned) <= 80:
            return cleaned
    return "博客文章"


@app.post("/generate_outline")
def generate_outline(request: BlogRequest) -> dict[str, str]:
    validate_notes(request.raw_notes)
    request_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
    logger.info(
        "generate_outline started request_id=%s input_chars=%s planner_model=%s",
        request_id,
        len(request.raw_notes),
        PLANNER_MODEL,
    )

    try:
        started_at = datetime.now()
        generated_outline = outline_chain.invoke({"raw_notes": request.raw_notes})
        logger.info(
            "generate_outline finished request_id=%s elapsed_ms=%s",
            request_id,
            int((datetime.now() - started_at).total_seconds() * 1000),
        )
        return {"outline": generated_outline}
    except Exception as exc:
        logger.exception("outline generation failed request_id=%s error=%s", request_id, exc)
        message = str(exc).lower()
        if "timed out" in message or "timeout" in message:
            raise HTTPException(
                status_code=504,
                detail=(
                    f"模型请求超时，当前超时时间为 {MODEL_TIMEOUT_SECONDS} 秒。"
                    "请尝试缩短输入内容、提升 MODEL_TIMEOUT_SECONDS，或检查 DeepSeek/SiliconFlow 网络状态。"
                ),
            ) from exc
        raise HTTPException(status_code=500, detail="大纲生成失败，请查看容器日志定位原因") from exc
