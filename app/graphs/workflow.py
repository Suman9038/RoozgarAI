from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from urllib.parse import urlparse

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph

from app.core.config import settings
from app.graphs.nodes import (
    banner_agent_node,
    banner_review_node,
    diff_node,
    export_node,
    greeting_node,
    guardrail_node,
    jd_review_node,
    persist_node,
    questioning_node,
    reject_node,
    render_banner_node,
    route_after_banner_agent,
    route_after_guardrail,
    route_after_questioning,
    synthesis_node,
)
from app.graphs.state import ConversationalJobState
from app.graphs.tools import banner_tool_node
from app.schemas.chat_schemas import PreviewPanel


def get_postgres_checkpoint_dsn(raw_dsn: str | None = None) -> str:
    """Validate and convert SQLAlchemy asyncpg DSN to a libpq URI preserving SSL/query params."""
    dsn = (raw_dsn if raw_dsn is not None else settings.DATABASE_URL).strip()
    if dsn.startswith("postgresql+asyncpg://"):
        dsn = "postgresql://" + dsn.removeprefix("postgresql+asyncpg://")
    parsed = urlparse(dsn)
    if parsed.scheme not in {"postgresql", "postgres"} or not parsed.hostname:
        raise ValueError("Checkpointer requires a valid PostgreSQL DSN (postgresql:// or postgresql+asyncpg://)")
    return dsn


@asynccontextmanager
async def create_postgres_checkpointer(dsn: str | None = None) -> AsyncIterator[AsyncPostgresSaver]:
    """
    Initialize AsyncPostgresSaver ONCE during FastAPI lifespan startup (never per request)
    and close it cleanly on shutdown.
    Note: on Windows Python 3.12, use asyncio.WindowsSelectorEventLoopPolicy() for psycopg async.
    """
    conn_str = get_postgres_checkpoint_dsn(dsn)
    async with AsyncPostgresSaver.from_conn_string(conn_str) as saver:
        await saver.setup()
        yield saver


def build_preview_panel(state: dict[str, Any]) -> PreviewPanel:
    """Project ChatGPT-style right panel payload directly from graph state (avoids duplicate checkpoints)."""
    mode = state.get("preview_panel_mode") or "none"
    if mode == "jd" and state.get("active_bundle"):
        bundle = state["active_bundle"]
        if not bundle.get("draft_jd"):
            return PreviewPanel(mode="none", payload=None)
        return PreviewPanel(
            mode="jd",
            payload={
                "selected_format": (
                    state["selected_format"].value
                    if hasattr(state.get("selected_format"), "value")
                    else state.get("selected_format")
                ),
                "available_formats": bundle.get("available_formats", {}),
                "draft_jd": bundle.get("draft_jd"),
                "diff_preview": state.get("diff_preview"),
            },
        )
    if mode == "banner" and (state.get("banner_url") or state.get("social_image_url")):
        return PreviewPanel(
            mode="banner",
            payload={
                "banner_url": state.get("banner_url"),
                "social_image_url": state.get("social_image_url"),
                "banner_input": state.get("banner_input"),
                "font_notice": state.get("font_notice"),
                "color_notice": state.get("color_notice"),
            },
        )
    return PreviewPanel(mode="none", payload=None)


def build_recruiter_graph(checkpointer=None):
    """Compile the single autonomous Roozgar AI recruiter StateGraph."""
    graph = StateGraph(ConversationalJobState)

    graph.add_node("guardrail_node", guardrail_node)
    graph.add_node("reject_node", reject_node)
    graph.add_node("greeting_node", greeting_node)
    graph.add_node("questioning_node", questioning_node)
    graph.add_node("synthesis_node", synthesis_node)
    graph.add_node(
        "jd_review_node",
        jd_review_node,
        destinations={
            "jd_review_node": "select_format / retry",
            "diff_node": "edit_diff",
            "questioning_node": "back_to_questions",
            "render_banner_node": "confirm (stale banner)",
            END: "confirm (new banner)",
        },
    )
    graph.add_node("diff_node", diff_node)
    graph.add_node("banner_agent_node", banner_agent_node)
    graph.add_node("banner_tools", banner_tool_node)
    graph.add_node("render_banner_node", render_banner_node)
    graph.add_node(
        "banner_review_node",
        banner_review_node,
        destinations={
            "export_node": "approve",
            "banner_agent_node": "chat",
            "render_banner_node": "tweak_style / regenerate",
            "diff_node": "edit_job_details",
            "jd_review_node": "back_to_jd",
            "banner_review_node": "invalid retry",
        },
    )
    graph.add_node("export_node", export_node)
    graph.add_node("persist_node", persist_node)

    graph.add_edge(START, "guardrail_node")
    graph.add_conditional_edges(
        "guardrail_node",
        route_after_guardrail,
        {
            "reject": "reject_node",
            "greeting": "greeting_node",
            "questioning": "questioning_node",
            "back_to_job_details": "diff_node",
            "banner_agent": "banner_agent_node",
            "export": "export_node",
        },
    )

    graph.add_edge("reject_node", END)
    graph.add_edge("greeting_node", END)
    graph.add_conditional_edges(
        "questioning_node",
        route_after_questioning,
        {"ask_more": END, "synthesize": "synthesis_node"},
    )
    graph.add_edge("synthesis_node", "jd_review_node")
    graph.add_edge("diff_node", "jd_review_node")

    graph.add_conditional_edges(
        "banner_agent_node",
        route_after_banner_agent,
        {"tools": "banner_tools", "render": "render_banner_node", "ask_user": END},
    )
    graph.add_edge("banner_tools", "banner_agent_node")
    graph.add_edge("render_banner_node", "banner_review_node")

    graph.add_edge("export_node", "persist_node")
    graph.add_edge("persist_node", END)

    return graph.compile(checkpointer=checkpointer)
