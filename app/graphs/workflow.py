from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlparse

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph

from app.core.config import settings
from app.graphs.nodes import canvas_agent_node, route_after_canvas_agent
from app.graphs.state import ConversationalJobState
from app.graphs.tools import canvas_tool_node
from app.schemas.chat_schemas import CanvasPanel, PreviewPanel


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


def build_canvas_panel(state: dict[str, Any]) -> CanvasPanel:
    """Project tabbed ChatGPT Canvas payload directly from graph state (avoids duplicate checkpoints)."""
    bundle = state.get("active_bundle") or {}
    available_tabs: list[str] = []

    jd_payload: dict[str, Any] | None = None
    if bundle and bundle.get("draft_jd"):
        available_tabs.append("jd")
        sel = state.get("selected_format")
        jd_payload = {
            "selected_format": sel.value if hasattr(sel, "value") else sel,
            "available_formats": bundle.get("available_formats", {}),
            "draft_jd": bundle.get("draft_jd"),
            "knockout_criteria": bundle.get("knockout_criteria"),
            "tags": bundle.get("tags"),
            "diff_preview": state.get("diff_preview"),
        }

    banner_payload: dict[str, Any] | None = None
    if state.get("banner_url") or state.get("social_image_url"):
        available_tabs.append("banner")
        banner_payload = {
            "banner_url": state.get("banner_url"),
            "social_image_url": state.get("social_image_url"),
            "banner_input": state.get("banner_input"),
            "font_notice": state.get("font_notice"),
            "color_notice": state.get("color_notice"),
            "is_banner_stale": bool(state.get("is_banner_stale")),
        }

    export_payload: dict[str, Any] | None = None
    if state.get("export_bundle"):
        available_tabs.append("export")
        export_payload = state.get("export_bundle")

    requested = state.get("active_tab") or "none"
    active_tab = requested if requested in available_tabs else (available_tabs[-1] if available_tabs else "none")
    return CanvasPanel(
        active_tab=active_tab,  # type: ignore[arg-type]
        available_tabs=available_tabs,  # type: ignore[arg-type]
        jd=jd_payload,
        banner=banner_payload,
        export=export_payload,
    )


def build_preview_panel(state: dict[str, Any]) -> PreviewPanel:
    """Backward-compatible single-mode projection derived from build_canvas_panel."""
    canvas = build_canvas_panel(state)
    if canvas.active_tab == "jd" and canvas.jd:
        return PreviewPanel(mode="jd", payload=canvas.jd)
    if canvas.active_tab == "banner" and canvas.banner:
        return PreviewPanel(mode="banner", payload=canvas.banner)
    return PreviewPanel(mode="none", payload=None)


def build_recruiter_graph(checkpointer=None):
    """Compile the lean 2-node Zero-Button Pure Chat + Live Canvas StateGraph."""
    graph = StateGraph(ConversationalJobState)

    graph.add_node("canvas_agent_node", canvas_agent_node)
    graph.add_node("canvas_tools", canvas_tool_node)

    graph.add_edge(START, "canvas_agent_node")
    graph.add_conditional_edges(
        "canvas_agent_node",
        route_after_canvas_agent,
        {"tools": "canvas_tools", "done": END},
    )
    graph.add_edge("canvas_tools", "canvas_agent_node")

    return graph.compile(checkpointer=checkpointer)
