import json
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.core.storage import StoredFile
from app.graphs import nodes
from app.graphs.state import build_thread_id, merge_dict
from app.graphs.workflow import build_preview_panel, build_recruiter_graph, get_postgres_checkpoint_dsn
from app.schemas.enums import (
    BrandingChoiceEnum,
    EmploymentTypeEnum,
    JDFormatEnum,
    PhaseEnum,
    SeniorityLevelEnum,
    WorkArrangementEnum,
)
from app.schemas.job_schemas import (
    CompleteJobBundle,
    JobDescriptionDraft,
    JobDetails,
    JobTags,
    KnockoutCriteria,
    KnockoutQuestion,
)
from app.services.banner_service import BannerRenderResult, SocialRenderResult


def _make_bundle() -> CompleteJobBundle:
    details = JobDetails(
        title="Senior Python Engineer",
        company_name="RoozgarAI",
        location="Bengaluru",
        work_arrangement=WorkArrangementEnum.HYBRID,
        employment_type=EmploymentTypeEnum.FULL_TIME,
        seniority_level=SeniorityLevelEnum.SENIOR,
        required_skills=["Python", "FastAPI"],
        salary_range="18-25 LPA",
        min_salary=1800000,
        max_salary=2500000,
    )
    formats = {
        fmt.value: JobDescriptionDraft(
            format_style=fmt,
            title="Senior Python Engineer",
            content_html=f"<p>{fmt.value} JD</p>",
            content_markdown=f"## {fmt.value} JD",
            summary=f"{fmt.value} summary",
            word_count=30,
        )
        for fmt in JDFormatEnum
    }
    return CompleteJobBundle(
        job_details=details,
        draft_jd=formats[JDFormatEnum.MODERN_TECH.value],
        available_formats=formats,
        knockout_criteria=KnockoutCriteria(
            screening_questions=[
                KnockoutQuestion(question="Have Python?", question_type="boolean", ideal_answer="Yes")
            ]
        ),
        tags=JobTags(seniority_badge="Senior", industry_category="Software", role_type_badge="Full-Time"),
    )


def _fake_structured_llm(result_obj):
    runnable = MagicMock()
    runnable.ainvoke = AsyncMock(return_value=result_obj)
    llm = MagicMock()
    llm.with_structured_output = MagicMock(return_value=runnable)
    return llm


def _fake_stored(fid: str, category: str = "banners") -> StoredFile:
    return StoredFile(
        file_id=fid,
        file_name=f"{fid}.webp",
        category=category,
        mime_type="image/webp",
        original_size=100,
        stored_size=80,
        view_url=f"https://appwrite.test/{fid}",
    )


class _FakeAsyncDB:
    def __init__(self, job_id: UUID | None = None, conv_rowcount: int = 1, in_tx: bool = False):
        self.job_id = job_id
        self.conv_rowcount = conv_rowcount
        self._in_tx = in_tx
        self.executed: list = []
        self.flushed = False
        self.began = False

    def in_transaction(self) -> bool:
        return self._in_tx

    def begin(self):
        self.began = True

        @asynccontextmanager
        async def _cm():
            yield self

        return _cm()

    async def flush(self) -> None:
        self.flushed = True

    async def execute(self, stmt):
        self.executed.append(stmt)
        sql_text = str(stmt)
        if "INSERT INTO job_records" in sql_text:
            return SimpleNamespace(scalar_one_or_none=lambda: self.job_id)
        if "UPDATE conversations" in sql_text:
            return SimpleNamespace(rowcount=self.conv_rowcount)
        return SimpleNamespace(rowcount=1)


class TestPhase4Graph(unittest.IsolatedAsyncioTestCase):
    def test_merge_dict_dsn_validation_and_preview_panel(self) -> None:
        self.assertEqual(merge_dict({"a": 1, "logo_url": "x"}, {"b": 2, "logo_url": None}), {"a": 1, "b": 2})
        self.assertEqual(merge_dict({"a": 1}, None), {})
        self.assertEqual(build_thread_id("comp-1", "conv-9"), "comp-1:conv-9")
        self.assertNotEqual(build_thread_id("comp-1", "same-id"), build_thread_id("comp-2", "same-id"))

        # Preserves SSL query params and rejects non-Postgres DSNs.
        self.assertEqual(
            get_postgres_checkpoint_dsn("postgresql+asyncpg://u:p@host:5432/db?sslmode=require"),
            "postgresql://u:p@host:5432/db?sslmode=require",
        )
        for bad_dsn in ("", "sqlite:///tmp.db", "mysql://u:p@host/db"):
            with self.assertRaises(ValueError):
                get_postgres_checkpoint_dsn(bad_dsn)

        # Preview panel safety checks.
        self.assertEqual(build_preview_panel({"preview_panel_mode": "invalid"}).mode, "none")
        self.assertEqual(build_preview_panel({"preview_panel_mode": "jd", "active_bundle": {}}).mode, "none")
        self.assertEqual(build_preview_panel({"preview_panel_mode": "banner"}).mode, "none")

    def test_tenant_scope_fails_closed(self) -> None:
        base_state = {"company_id": "c1", "user_id": "u1"}
        # Missing config or state identity must raise.
        for bad_state, bad_cfg in (
            ({"company_id": None, "user_id": "u1"}, {"configurable": {"company_id": "c1", "user_id": "u1"}}),
            ({"company_id": "c1", "user_id": None}, {"configurable": {"company_id": "c1", "user_id": "u1"}}),
            (base_state, {"configurable": {"user_id": "u1"}}),
            (base_state, {"configurable": {"company_id": "c1"}}),
            (base_state, {"configurable": {"company_id": "c2", "user_id": "u1"}}),
            (base_state, {"configurable": {"company_id": "c1", "user_id": "u2"}}),
        ):
            with self.assertRaises(PermissionError):
                nodes._assert_tenant_scope(bad_state, bad_cfg)
        self.assertEqual(
            nodes._assert_tenant_scope(base_state, {"configurable": {"company_id": "c1", "user_id": "u1"}}),
            ("c1", "u1"),
        )

    def test_guardrail_routing_priority_matrix(self) -> None:
        bundle = {"draft_jd": {}}
        cases = [
            ({"is_off_topic": True, "current_phase": "BANNER", "intent": "export", "active_bundle": bundle}, "reject"),
            ({"current_phase": "BANNER", "intent": "export", "active_bundle": bundle}, "export"),
            ({"current_phase": "BANNER", "intent": "greeting", "active_bundle": bundle}, "banner_agent"),
            ({"current_phase": "GREETING", "intent": "greeting"}, "greeting"),
            ({"current_phase": "BANNER", "intent": "back_to_job_details", "active_bundle": bundle}, "back_to_job_details"),
            ({"current_phase": "QUESTIONING", "intent": "banner"}, "questioning"),
            ({"current_phase": "COMPLETED", "intent": "jd_flow", "active_bundle": bundle}, "export"),
        ]
        for state, expected in cases:
            self.assertEqual(nodes.route_after_guardrail(state), expected, state)

    async def test_off_topic_reject_and_personalized_hf_greeting(self) -> None:
        graph = build_recruiter_graph(checkpointer=InMemorySaver())
        cfg = {"configurable": {"thread_id": build_thread_id("c1", "v1"), "company_id": "c1", "user_id": "u1"}}

        guard_llm = _fake_structured_llm(
            nodes.GuardrailDecision(
                is_off_topic=True,
                intent="jd_flow",
                reply_message="I only help with JDs and hiring banners — share a role to get started.",
            )
        )
        with patch.object(nodes, "get_fast_llm", return_value=guard_llm):
            out = await graph.ainvoke(
                {
                    "conversation_id": "v1",
                    "company_id": "c1",
                    "user_id": "u1",
                    "user_name": "Suman",
                    "current_phase": PhaseEnum.GREETING.value,
                    "messages": [HumanMessage(content="What is the weather in Delhi?")],
                },
                cfg,
            )
        self.assertTrue(out["is_off_topic"])
        self.assertIn("hiring banners", out["bot_message"])

        # Personalized HF greeting.
        cfg_g = {"configurable": {"thread_id": build_thread_id("c1", "g1"), "company_id": "c1", "user_id": "u1"}}
        fake_hf = MagicMock()
        fake_hf.ainvoke = AsyncMock(return_value=AIMessage(content="Hi Suman. Share your role details to draft a JD."))
        with patch.object(nodes.settings, "USE_LOCAL_HF_GREETING", True), \
             patch.object(nodes, "get_fast_llm", return_value=_fake_structured_llm(nodes.GuardrailDecision(intent="greeting"))), \
             patch.object(nodes, "get_hf_llm", return_value=fake_hf):
            out_g = await graph.ainvoke(
                {
                    "conversation_id": "g1",
                    "company_id": "c1",
                    "user_id": "u1",
                    "user_name": "Suman",
                    "current_phase": PhaseEnum.GREETING.value,
                    "messages": [HumanMessage(content="Hello")],
                },
                cfg_g,
            )
        self.assertIn("Suman", out_g["bot_message"])
        self.assertEqual(out_g["current_phase"], PhaseEnum.QUESTIONING.value)

        # Guardrail receives previous assistant question so short/typo replies ("fershers") stay ON-topic.
        ctx_llm = _fake_structured_llm(nodes.GuardrailDecision(is_off_topic=False, intent="jd_flow"))
        with patch.object(nodes, "get_fast_llm", return_value=ctx_llm):
            g_out = await nodes.guardrail_node(
                {
                    "company_id": "c1",
                    "user_id": "u1",
                    "current_phase": PhaseEnum.QUESTIONING.value,
                    "messages": [
                        AIMessage(content="Could you let me know the seniority level for this role?"),
                        HumanMessage(content="fershers"),
                    ],
                },
                {"configurable": {"company_id": "c1", "user_id": "u1"}},
            )
        sent_prompt = ctx_llm.with_structured_output.return_value.ainvoke.call_args.args[0]
        self.assertIn("seniority level", sent_prompt)
        self.assertFalse(g_out["is_off_topic"])

    async def test_diff_node_returns_validated_normalized_patch(self) -> None:
        bundle = _make_bundle().model_dump(mode="json")
        diff_res = nodes.DiffEditResult(
            updated_fields={
                "location": "  Pune  ",
                "required_skills": [" Python ", "Docker", "python"],
                "department": None,
            },
            content_html="<p>Updated Pune JD</p>",
            content_markdown="Updated Pune JD",
            summary="Moved to Pune.",
            word_count=3,
        )
        state = {
            "job_details": {**bundle["job_details"], "department": "Old Dept"},
            "active_bundle": bundle,
            "selected_format": JDFormatEnum.MODERN_TECH.value,
            "pending_edit_instruction": "Move to Pune, add Docker, clear department",
        }
        with patch.object(nodes, "get_fast_llm", return_value=_fake_structured_llm(diff_res)):
            out = await nodes.diff_node(state)

        # Normalized values + explicit None deletion returned (matches active_bundle!).
        self.assertEqual(out["job_details"]["location"], "Pune")
        self.assertEqual(out["job_details"]["required_skills"], ["Python", "Docker"])
        self.assertIsNone(out["job_details"]["department"])
        self.assertNotIn("title", out["job_details"])  # Untouched fields stay untouched!
        merged = merge_dict(state["job_details"], out["job_details"])
        self.assertNotIn("department", merged)
        self.assertEqual(merged["required_skills"], ["Python", "Docker"])

    async def test_brand_replacement_and_multi_tool_ordering(self) -> None:
        # 1. Switching Google -> Microsoft clears Google's stale logo_url and flags logo_source="scrape".
        existing = {"company_name": "Google", "logo_url": "https://google.com/logo.png", "palette": {"primary_color": "#4285F4"}}
        new_scrape = {"company_name": "Microsoft", "palette": {"primary_color": "#00A4EF"}}
        patch_dict = nodes._build_brand_replacement_patch(existing, new_scrape)
        merged = merge_dict(existing, patch_dict)
        self.assertEqual(merged["company_name"], "Microsoft")
        self.assertNotIn("logo_url", merged)

        # 1b. Upload -> subsequent scrape preserves uploaded logo explicitly (logo_source="upload").
        uploaded_brand = {"logo_file_id": "logos_abc", "company_name": "Old"}
        scrape_with_logo = {"company_name": "Microsoft", "logo_url": "https://microsoft.com/logo.png"}
        up_patch = nodes._build_brand_replacement_patch(uploaded_brand, scrape_with_logo)
        up_merged = merge_dict(uploaded_brand, up_patch)
        self.assertEqual(up_merged["logo_file_id"], "logos_abc")
        self.assertEqual(up_merged["logo_source"], "upload")
        self.assertEqual(up_merged["company_name"], "Microsoft")

        # 1c. Explicit logo_source="scrape" uses scraped logo_url even if stale logo_file_id exists.
        with patch.object(nodes.storage_service, "download_file", AsyncMock(return_value=b"up")) as up_dl, \
             patch.object(nodes, "download_logo_bytes", AsyncMock(return_value=b"sc")) as sc_dl:
            got = await nodes._resolve_logo_bytes(
                {
                    "branding_mode": "SCRAPE",
                    "brand_details": {
                        "logo_source": "scrape",
                        "logo_file_id": "logos_old",
                        "logo_url": "https://microsoft.com/logo.png",
                    },
                }
            )
            self.assertEqual(got, b"sc")
            sc_dl.assert_awaited_once()
            up_dl.assert_not_awaited()

        # 2. If LLM emits [scrape_company_branding, prepare_banner_config], scrape MUST run first!
        both_ai = AIMessage(
            content="",
            tool_calls=[
                {"name": "scrape_company_branding", "args": {"website_url": "https://microsoft.com"}, "id": "s1"},
                {"name": "prepare_banner_config", "args": {"branding_mode": "SCRAPE"}, "id": "p1"},
            ],
        )
        bound = MagicMock()
        bound.ainvoke = AsyncMock(return_value=both_ai)
        llm = MagicMock()
        llm.bind_tools = MagicMock(return_value=bound)

        with patch.object(nodes, "get_fast_llm", return_value=llm):
            out = await nodes.banner_agent_node(
                {
                    "messages": [HumanMessage(content="Scrape microsoft.com and make banner")],
                    "tool_attempts": 0,
                    "job_details": {"title": "Dev", "company_name": "Microsoft", "location": "Delhi"},
                }
            )
        self.assertEqual(out["banner_route"], "tools")
        self.assertEqual([c["name"] for c in out["messages"][0].tool_calls], ["scrape_company_branding"])

        # 3. Invalid prepare_banner_config hex color returns polite retry message instead of crashing.
        bad_cfg_ai = AIMessage(
            content="",
            tool_calls=[{"name": "prepare_banner_config", "args": {"branding_mode": "SKIP", "brand_color_hex": "teal"}, "id": "p2"}],
        )
        bound_bad = MagicMock()
        bound_bad.ainvoke = AsyncMock(return_value=bad_cfg_ai)
        llm_bad = MagicMock()
        llm_bad.bind_tools = MagicMock(return_value=bound_bad)
        with patch.object(nodes, "get_fast_llm", return_value=llm_bad):
            out_bad = await nodes.banner_agent_node(
                {
                    "messages": [HumanMessage(content="Use teal")],
                    "tool_attempts": 0,
                    "job_details": {"title": "Dev", "company_name": "Microsoft", "location": "Delhi"},
                }
            )
        self.assertEqual(out_bad["banner_route"], "ask_user")
        self.assertIn("Invalid banner configuration", out_bad["bot_message"])

        # 4. Scrape loop stops cleanly at MAX_SCRAPE_ATTEMPTS and does NOT leave dangling tool_calls.
        scrape_ai = AIMessage(
            content="",
            tool_calls=[{"name": "scrape_company_branding", "args": {"website_url": "https://acme.com"}, "id": "t1"}],
        )
        bound_loop = MagicMock()
        bound_loop.ainvoke = AsyncMock(return_value=scrape_ai)
        llm_loop = MagicMock()
        llm_loop.bind_tools = MagicMock(return_value=bound_loop)
        with patch.object(nodes, "get_fast_llm", return_value=llm_loop):
            out_loop = await nodes.banner_agent_node(
                {
                    "messages": [
                        HumanMessage(content="https://acme.com"),
                        ToolMessage(content='{"is_scraped": false}', name="scrape_company_branding", tool_call_id="t0"),
                    ],
                    "tool_attempts": 1,
                    "job_details": {"title": "Dev", "company_name": "Acme", "location": "Delhi"},
                }
            )
        self.assertEqual(out_loop["banner_route"], "ask_user")
        self.assertFalse(getattr(out_loop["messages"][0], "tool_calls", None))

    async def test_banner_chat_logo_switching_random_color_and_preview_chat_reentry(self) -> None:
        from pydantic import ValidationError
        from app.schemas.banner_schemas import BannerToolInput

        # 1. font_family > 50 chars rejected (protects JobBanner.font_family String(50)).
        with self.assertRaises(ValidationError):
            BannerToolInput(branding_mode="SKIP", font_family="X" * 51)

        # 2. Multi-scrape batch trims to 1 scrape call and preserves ai_msg id/metadata.
        multi_ai = AIMessage(
            content="",
            id="msg-123",
            response_metadata={"provider": "groq"},
            tool_calls=[
                {"name": "scrape_company_branding", "args": {"website_url": "https://a.com"}, "id": "s1"},
                {"name": "scrape_company_branding", "args": {"website_url": "https://b.com"}, "id": "s2"},
                {"name": "prepare_banner_config", "args": {"branding_mode": "SCRAPE"}, "id": "p1"},
            ],
        )
        bound_m = MagicMock()
        bound_m.ainvoke = AsyncMock(return_value=multi_ai)
        llm_m = MagicMock()
        llm_m.bind_tools = MagicMock(return_value=bound_m)
        with patch.object(nodes, "get_fast_llm", return_value=llm_m):
            out_m = await nodes.banner_agent_node(
                {
                    "messages": [HumanMessage(content="scrape a and b")],
                    "tool_attempts": 0,
                    "job_details": {"title": "Dev", "company_name": "Acme", "location": "Delhi"},
                }
            )
        self.assertEqual([c["id"] for c in out_m["messages"][0].tool_calls], ["s1"])
        self.assertEqual(out_m["messages"][0].id, "msg-123")
        self.assertEqual(out_m["messages"][0].response_metadata, {"provider": "groq"})

        # 3. Chat explicitly switches upload -> scrape when logo_url is available.
        switch_ai = AIMessage(
            content="Switching to scraped logo.",
            tool_calls=[
                {
                    "name": "prepare_banner_config",
                    "args": {"branding_mode": "SCRAPE", "logo_source": "scrape", "font_family": "Poppins"},
                    "id": "sw1",
                }
            ],
        )
        bound_sw = MagicMock()
        bound_sw.ainvoke = AsyncMock(return_value=switch_ai)
        llm_sw = MagicMock()
        llm_sw.bind_tools = MagicMock(return_value=bound_sw)
        with patch.object(nodes, "get_fast_llm", return_value=llm_sw):
            out_sw = await nodes.banner_agent_node(
                {
                    "messages": [HumanMessage(content="Use scraped logo, not my upload")],
                    "tool_attempts": 1,
                    "brand_details": {
                        "logo_file_id": "logos_up1",
                        "logo_url": "https://microsoft.com/logo.png",
                        "logo_source": "upload",
                    },
                    "job_details": {"title": "Dev", "company_name": "Microsoft", "location": "Delhi"},
                }
            )
        self.assertEqual(out_sw["banner_route"], "render")
        self.assertEqual(out_sw["brand_details"]["logo_source"], "scrape")

        # 4. Chat asking for logo_source='scrape' when no logo_url exists politely asks user.
        with patch.object(nodes, "get_fast_llm", return_value=llm_sw):
            out_no_logo = await nodes.banner_agent_node(
                {
                    "messages": [HumanMessage(content="Use scraped logo")],
                    "tool_attempts": 1,
                    "brand_details": {"logo_file_id": "logos_up1", "logo_source": "upload"},
                    "job_details": {"title": "Dev", "company_name": "Microsoft", "location": "Delhi"},
                }
            )
        self.assertEqual(out_no_logo["banner_route"], "ask_user")
        self.assertIn("No scraped website logo", out_no_logo["bot_message"])

        # 5. use_random_color=True bypasses scraped palette.primary_color and resets afterward.
        bundle = _make_bundle()
        b_res = BannerRenderResult(image_bytes=b"png", primary_color="#12AB34", font_family="Poppins")
        with patch.object(
            nodes.banner_service, "generate_job_assets", AsyncMock(return_value=((b_res, _fake_stored("ban_r")), None))
        ) as gen_mock, patch.object(nodes, "_resolve_logo_bytes", AsyncMock(return_value=None)):
            rand_out = await nodes.render_banner_node(
                {
                    "job_details": bundle.job_details.model_dump(mode="json"),
                    "branding_mode": "SCRAPE",
                    "brand_details": {"palette": {"primary_color": "#4285F4"}},
                    "banner_input": {"brand_color_hex": None, "use_random_color": True, "font_family": "Poppins"},
                }
            )
        self.assertIsNone(gen_mock.call_args.kwargs["brand_color"])
        self.assertFalse(rand_out["banner_input"]["use_random_color"])
        self.assertEqual(rand_out["banner_input"]["brand_color_hex"], "#12AB34")

        # 6. banner_review_node supports explicit null color reset & free-form chat re-entry.
        with patch.object(nodes, "interrupt", return_value={"action": "tweak_style", "brand_color_hex": None}):
            cmd_clear = nodes.banner_review_node(
                {
                    "banner_input": {"branding_mode": "SCRAPE", "brand_color_hex": "#4285F4", "font_family": "Inter"},
                    "brand_details": {"palette": {"primary_color": "#4285F4"}},
                }
            )
        self.assertEqual(cmd_clear.goto, "render_banner_node")
        self.assertIsNone(cmd_clear.update["banner_input"]["brand_color_hex"])
        self.assertTrue(cmd_clear.update["banner_input"]["use_random_color"])

        with patch.object(nodes, "interrupt", return_value={"action": "chat", "message": "scrape https://stripe.com"}):
            cmd_chat = nodes.banner_review_node({"banner_input": {}})
        self.assertEqual(cmd_chat.goto, "banner_agent_node")
        self.assertEqual(cmd_chat.update["messages"][0].content, "scrape https://stripe.com")
        self.assertEqual(cmd_chat.update["preview_panel_mode"], "none")

        # 7. banner_review_node rejects logo switch when target logo is absent.
        with patch.object(nodes, "interrupt", return_value={"action": "tweak_style", "logo_source": "scrape"}):
            cmd_bad_logo = nodes.banner_review_node(
                {
                    "banner_input": {"branding_mode": "UPLOAD"},
                    "brand_details": {"logo_file_id": "logos_1", "logo_source": "upload"},
                }
            )
        self.assertEqual(cmd_bad_logo.goto, "banner_review_node")
        self.assertIn("No scraped website logo", cmd_bad_logo.update["bot_message"])

        # 8. _resolve_logo_bytes with logo_source='scrape' does NOT silently fall back to uploaded logo.
        with patch.object(nodes.storage_service, "download_file", AsyncMock(return_value=b"up")) as up_dl, \
             patch.object(nodes, "download_logo_bytes", AsyncMock(return_value=None)) as sc_dl:
            res = await nodes._resolve_logo_bytes(
                {
                    "branding_mode": "SCRAPE",
                    "brand_details": {
                        "logo_source": "scrape",
                        "logo_file_id": "logos_old",
                        "logo_url": "https://example.com/broken.png",
                    },
                }
            )
        self.assertIsNone(res)
        sc_dl.assert_awaited_once()
        up_dl.assert_not_awaited()

    async def test_render_banner_validates_inputs_and_handles_failure(self) -> None:
        # Missing required fields returns meaningful questioning redirect instead of KeyError.
        out = await nodes.render_banner_node({"job_details": {"title": "Only Title"}})
        self.assertEqual(out["current_phase"], PhaseEnum.QUESTIONING.value)
        self.assertEqual(out["preview_panel_mode"], "none")

        # Render error preserves previous banner state without crashing.
        bundle = _make_bundle()
        with patch.object(nodes.banner_service, "generate_job_assets", AsyncMock(side_effect=RuntimeError("boom"))):
            err_out = await nodes.render_banner_node(
                {
                    "job_details": bundle.job_details.model_dump(mode="json"),
                    "banner_url": "https://appwrite.test/old",
                }
            )
        self.assertEqual(err_out["preview_panel_mode"], "banner")
        self.assertIn("Could not render", err_out["bot_message"])

    async def test_persist_node_requires_db_and_enforces_tenant_safety(self) -> None:
        conv_id, company_id, user_id = str(uuid4()), str(uuid4()), str(uuid4())
        bundle = _make_bundle().model_dump(mode="json")
        state = {
            "conversation_id": conv_id,
            "company_id": company_id,
            "user_id": user_id,
            "selected_format": JDFormatEnum.MODERN_TECH.value,
            "active_bundle": bundle,
            "job_details": bundle["job_details"],
            "banner_url": "https://appwrite.test/b1",
            "banner_file_id": "b1",
            "raw_scene_file_id": "raw_1",
        }

        # 1. Missing db raises (never reports false COMPLETED or deletes raw_scene!).
        with patch.object(nodes.storage_service, "delete_file", AsyncMock()) as del_mock:
            with self.assertRaises(RuntimeError):
                await nodes.persist_node(state, {"configurable": {"company_id": company_id, "user_id": user_id}})
            del_mock.assert_not_awaited()

        # 2. Cross-tenant ON CONFLICT returns None -> raises PermissionError, skips delete.
        conflict_db = _FakeAsyncDB(job_id=None)
        with patch.object(nodes.storage_service, "delete_file", AsyncMock()) as del_mock:
            with self.assertRaises(PermissionError):
                await nodes.persist_node(
                    state, {"configurable": {"company_id": company_id, "user_id": user_id, "db": conflict_db}}
                )
            del_mock.assert_not_awaited()

        # 3. Conversation ownership mismatch (rowcount == 0) raises PermissionError.
        wrong_conv_db = _FakeAsyncDB(job_id=uuid4(), conv_rowcount=0)
        with self.assertRaises(PermissionError):
            await nodes.persist_node(
                state, {"configurable": {"company_id": company_id, "user_id": user_id, "db": wrong_conv_db}}
            )

        # 4. Existing active transaction -> reuses it with flush(), keeps raw_scene_file_id (no pre-commit delete!).
        tx_db = _FakeAsyncDB(job_id=uuid4(), conv_rowcount=1, in_tx=True)
        with patch.object(nodes.storage_service, "delete_file", AsyncMock()) as del_mock:
            saved = await nodes.persist_node(
                state, {"configurable": {"company_id": company_id, "user_id": user_id, "db": tx_db}}
            )
            self.assertEqual(saved["current_phase"], PhaseEnum.COMPLETED.value)
            self.assertFalse(tx_db.began)
            self.assertTrue(tx_db.flushed)
            self.assertEqual(saved["raw_scene_file_id"], "raw_1")
            del_mock.assert_not_awaited()

        # 5. Owned transaction (in_tx=False) -> commits via begin(), then deletes raw_scene_file_id and clears pointer.
        owned_db = _FakeAsyncDB(job_id=uuid4(), conv_rowcount=1, in_tx=False)
        with patch.object(nodes.storage_service, "delete_file", AsyncMock()) as del_mock:
            saved_owned = await nodes.persist_node(
                state, {"configurable": {"company_id": company_id, "user_id": user_id, "db": owned_db}}
            )
            self.assertTrue(owned_db.began)
            self.assertFalse(owned_db.flushed)
            self.assertIsNone(saved_owned["raw_scene_file_id"])
            del_mock.assert_awaited_once_with("raw_1")

        # 6. H2: empty JD HTML/Markdown rejected before upsert.
        empty_jd_state = {
            **state,
            "active_bundle": {**bundle, "draft_jd": {"content_html": "   ", "content_markdown": ""}},
        }
        with self.assertRaises(ValueError):
            await nodes.persist_node(
                empty_jd_state,
                {"configurable": {"company_id": company_id, "user_id": user_id, "db": _FakeAsyncDB(job_id=uuid4())}},
            )

        # 7. H3: missing rowcount attribute fails closed with PermissionError.
        class _NoRowcountDB(_FakeAsyncDB):
            async def execute(self, stmt):
                if "UPDATE conversations" in str(stmt):
                    return SimpleNamespace()
                return await super().execute(stmt)

        with self.assertRaises(PermissionError):
            await nodes.persist_node(
                state, {"configurable": {"company_id": company_id, "user_id": user_id, "db": _NoRowcountDB(job_id=uuid4())}}
            )

    def test_h4_export_validation_and_h5_bounded_messages(self) -> None:
        from app.graphs.state import MAX_CHECKPOINT_MESSAGES, add_bounded_messages

        # H4: invalid/incomplete job_details raises ValueError instead of KeyError.
        with self.assertRaises(ValueError):
            nodes.export_node({"active_bundle": {"job_details": {"title": "Only Title"}}})

        # H4: company homepage is NOT emitted as job posting URL in JSON-LD.
        bundle = _make_bundle().model_dump(mode="json")
        out = nodes.export_node(
            {"active_bundle": bundle, "brand_details": {"website_url": "https://roozgar.ai", "logo_url": "https://roozgar.ai/logo.png"}}
        )
        self.assertNotIn("url", out["export_bundle"]["json_ld"])

        # H5: add_bounded_messages caps history without splitting AIMessage(tool_calls)/ToolMessage pair.
        msgs = [HumanMessage(content=f"m{i}") for i in range(MAX_CHECKPOINT_MESSAGES - 2)]
        msgs.append(AIMessage(content="", id="ai_tc", tool_calls=[{"name": "scrape_company_branding", "args": {"website_url": "https://a.com"}, "id": "tc1"}]))
        msgs.append(ToolMessage(content="{}", name="scrape_company_branding", tool_call_id="tc1", id="tm1"))
        extra = [HumanMessage(content=f"after_{i}") for i in range(MAX_CHECKPOINT_MESSAGES - 1)]
        capped = add_bounded_messages(msgs, extra)
        self.assertLessEqual(len(capped), MAX_CHECKPOINT_MESSAGES + 2)
        self.assertFalse(isinstance(capped[0], ToolMessage))

    async def test_full_hitl_lifecycle_backward_edit_stale_reset_and_cleanup(self) -> None:
        conv_id, company_id, user_id = str(uuid4()), str(uuid4()), str(uuid4())
        graph = build_recruiter_graph(checkpointer=InMemorySaver())
        fake_db = _FakeAsyncDB(job_id=uuid4(), conv_rowcount=1, in_tx=False)
        cfg = {
            "configurable": {
                "thread_id": build_thread_id(company_id, conv_id),
                "company_id": company_id,
                "user_id": user_id,
                "db": fake_db,
            }
        }
        bundle = _make_bundle()

        guard_ok = nodes.GuardrailDecision(is_off_topic=False, intent="jd_flow")
        slot_partial = nodes.JobSlotExtraction(title="Senior Python Engineer")
        slot_rest = nodes.JobSlotExtraction(
            company_name="RoozgarAI",
            location="Bengaluru",
            seniority_level=SeniorityLevelEnum.SENIOR,
            required_skills=["Python", "FastAPI"],
            salary_range="18-25 LPA",
        )
        guard_banner = nodes.GuardrailDecision(is_off_topic=False, intent="banner")
        diff_salary = nodes.DiffEditResult(
            updated_fields={"salary_range": "20-30 LPA"},
            content_html="<p>STARTUP_STORY JD 20-30 LPA</p>",
            content_markdown="## STARTUP_STORY JD 20-30 LPA",
            summary="Updated salary to 20-30 LPA.",
            word_count=32,
            changes=[nodes.DiffItem(field_name="salary_range", old_value="18-25 LPA", new_value="20-30 LPA", diff_type="modified")],
            diff_summary="Updated salary to 20-30 LPA.",
        )

        skip_ai = AIMessage(
            content="",
            tool_calls=[{"name": "prepare_banner_config", "args": {"branding_mode": "SKIP"}, "id": "skip1"}],
        )
        bound_skip = MagicMock()
        bound_skip.ainvoke = AsyncMock(return_value=skip_ai)

        fast_llm = MagicMock()
        fast_llm.bind_tools = MagicMock(return_value=bound_skip)
        fast_llm.with_structured_output = MagicMock(
            side_effect=[
                SimpleNamespace(ainvoke=AsyncMock(return_value=guard_ok)),
                SimpleNamespace(ainvoke=AsyncMock(return_value=slot_partial)),
                SimpleNamespace(ainvoke=AsyncMock(return_value=guard_ok)),
                SimpleNamespace(ainvoke=AsyncMock(return_value=slot_rest)),
                SimpleNamespace(ainvoke=AsyncMock(return_value=guard_banner)),
                SimpleNamespace(ainvoke=AsyncMock(return_value=diff_salary)),
            ]
        )
        synth_llm = _fake_structured_llm(bundle)

        counter = {"n": 0}
        deleted_ids: list[str] = []

        async def fake_generate_assets(**kwargs):
            counter["n"] += 1
            n = counter["n"]
            b_res = BannerRenderResult(image_bytes=b"pngA", primary_color="#0D9488", font_family="Poppins")
            s_res = SocialRenderResult(
                image_bytes=b"pngB",
                raw_scene_bytes=b"raw_scene_bytes" if kwargs.get("cached_scene_bytes") is None else kwargs["cached_scene_bytes"],
                primary_color="#0D9488",
                font_family="Poppins",
                scene_prompt="scene",
            )
            return (b_res, _fake_stored(f"ban_{n}", "banners")), (s_res, _fake_stored(f"soc_{n}", "social"))

        async def fake_upload(filename, content, category="social"):
            return _fake_stored("raw_scene_1", category)

        async def fake_download(file_id):
            return b"cached_raw_scene"

        async def fake_delete(file_id):
            deleted_ids.append(file_id)

        with patch.object(nodes, "get_fast_llm", return_value=fast_llm), \
             patch.object(nodes, "get_llm", return_value=synth_llm), \
             patch.object(nodes.banner_service, "generate_job_assets", side_effect=fake_generate_assets) as gen_mock, \
             patch.object(nodes.storage_service, "upload_file", side_effect=fake_upload), \
             patch.object(nodes.storage_service, "download_file", side_effect=fake_download) as dl_mock, \
             patch.object(nodes.storage_service, "delete_file", side_effect=fake_delete):

            t1 = await graph.ainvoke(
                {
                    "conversation_id": conv_id,
                    "company_id": company_id,
                    "user_id": user_id,
                    "user_name": "Suman",
                    "current_phase": PhaseEnum.QUESTIONING.value,
                    "messages": [HumanMessage(content="Hiring Senior Python Engineer")],
                },
                cfg,
            )
            self.assertTrue(t1["missing_fields"])
            self.assertEqual(build_preview_panel(t1).mode, "none")

            t2 = await graph.ainvoke(
                {"messages": [HumanMessage(content="RoozgarAI, Bengaluru, Senior, Python, FastAPI, 18-25 LPA")]},
                cfg,
            )
            self.assertIn("__interrupt__", t2)
            self.assertNotIn("content_html", json.dumps(t2["__interrupt__"][0].value))
            self.assertEqual(build_preview_panel(t2).mode, "jd")

            bad_r1 = await graph.ainvoke(Command(resume={}), cfg)
            self.assertIn("__interrupt__", bad_r1)

            switched = await graph.ainvoke(
                Command(resume={"action": "select_format", "selected_format": "STARTUP_STORY"}), cfg
            )
            self.assertEqual(switched["selected_format"], JDFormatEnum.STARTUP_STORY.value)
            self.assertEqual(synth_llm.with_structured_output.call_count, 1)

            confirmed = await graph.ainvoke(Command(resume={"action": "confirm"}), cfg)
            self.assertEqual(confirmed["current_phase"], PhaseEnum.BANNER.value)
            self.assertEqual(build_preview_panel(confirmed).mode, "none")

            b_preview = await graph.ainvoke({"messages": [HumanMessage(content="koi bhi random bana do")]}, cfg)
            self.assertEqual(b_preview["__interrupt__"][0].value["checkpoint"], "banner_preview")
            self.assertEqual(build_preview_panel(b_preview).mode, "banner")

            # Invalid tweak_style hex color re-pauses safely without crashing.
            bad_tweak = await graph.ainvoke(
                Command(resume={"action": "tweak_style", "brand_color_hex": "not-hex"}), cfg
            )
            self.assertIn("__interrupt__", bad_tweak)

            jd_again = await graph.ainvoke(
                Command(resume={"action": "edit_job_details", "instruction": "Change salary to 20-30 LPA"}), cfg
            )
            self.assertTrue(jd_again["is_banner_stale"])
            self.assertFalse(jd_again["needs_new_scene"])

            re_rendered = await graph.ainvoke(Command(resume={"action": "confirm"}), cfg)
            self.assertFalse(re_rendered["is_banner_stale"])
            self.assertFalse(re_rendered["needs_new_scene"])
            self.assertEqual(gen_mock.call_args.kwargs["cached_scene_bytes"], b"cached_raw_scene")
            self.assertIn("ban_1", deleted_ids)
            self.assertIn("soc_1", deleted_ids)

            final = await graph.ainvoke(Command(resume={"action": "approve"}), cfg)
            self.assertEqual(final["current_phase"], PhaseEnum.COMPLETED.value)
            self.assertTrue(fake_db.began)
            self.assertEqual(len(fake_db.executed), 3)  # JobRecord + JobBanner + Conversation
            self.assertIn("raw_scene_1", deleted_ids)
            self.assertGreaterEqual(dl_mock.await_count, 1)


if __name__ == "__main__":
    unittest.main()
