import json
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from app.core.storage import StoredFile
from app.graphs import nodes, tools
from app.graphs.state import MAX_CHECKPOINT_MESSAGES, add_bounded_messages, build_thread_id, merge_dict
from app.graphs.workflow import (
    build_canvas_panel,
    build_preview_panel,
    build_recruiter_graph,
    get_postgres_checkpoint_dsn,
)
from app.schemas.banner_schemas import BannerToolInput, BrandDetails, BrandPalette
from app.schemas.enums import (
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


def _make_bundle(question_count: int = 5) -> CompleteJobBundle:
    details = JobDetails(
        title="Senior Python Engineer",
        company_name="RoozgarAI",
        location="Bengaluru",
        work_arrangement=WorkArrangementEnum.HYBRID,
        employment_type=EmploymentTypeEnum.FULL_TIME,
        seniority_level=SeniorityLevelEnum.SENIOR,
        experience_years="3-5 years",
        required_skills=["Python", "FastAPI"],
        soft_skills=["Communication"],
        education="B.Tech CS",
        work_hour_flexibility="Flexible 9-6",
        salary_range="18-25 LPA",
        min_salary=1800000,
        max_salary=2500000,
        company_culture="High ownership",
    )
    formats = {
        fmt.value: JobDescriptionDraft(
            format_style=fmt,
            title="Senior Python Engineer",
            content_html=f"<h1>{fmt.value}</h1><p>Full JD</p>",
            content_markdown=f"# {fmt.value}\n\nFull JD",
            summary=f"{fmt.value} summary",
            word_count=45,
        )
        for fmt in JDFormatEnum
    }
    questions = [
        KnockoutQuestion(question=f"Question {i + 1}?", question_type="boolean", ideal_answer="Yes")
        for i in range(question_count)
    ]
    return CompleteJobBundle(
        job_details=details,
        draft_jd=formats[JDFormatEnum.MODERN_TECH.value],
        available_formats=formats,
        knockout_criteria=KnockoutCriteria(screening_questions=questions),
        tags=JobTags(
            seniority_badge="Senior",
            tech_stack_badges=["Python", "FastAPI"],
            industry_category="Software",
            role_type_badge="Full-Time",
        ),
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


def _parse_tool_msg(cmd) -> dict:
    return json.loads(cmd.update["messages"][0].content)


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


class TestCanvasGraph(unittest.IsolatedAsyncioTestCase):
    def test_state_helpers_dsn_and_canvas_panel(self) -> None:
        self.assertEqual(merge_dict({"a": 1, "logo_url": "x"}, {"b": 2, "logo_url": None}), {"a": 1, "b": 2})
        self.assertEqual(merge_dict({"a": 1}, None), {})
        self.assertEqual(build_thread_id("comp-1", "conv-9"), "comp-1:conv-9")
        self.assertNotEqual(build_thread_id("comp-1", "same"), build_thread_id("comp-2", "same"))

        self.assertEqual(
            get_postgres_checkpoint_dsn("postgresql+asyncpg://u:p@host:5432/db?sslmode=require"),
            "postgresql://u:p@host:5432/db?sslmode=require",
        )
        for bad_dsn in ("", "sqlite:///tmp.db", "mysql://u:p@host/db"):
            with self.assertRaises(ValueError):
                get_postgres_checkpoint_dsn(bad_dsn)

        # Bounded messages never split AIMessage(tool_calls) from ToolMessage.
        msgs = [HumanMessage(content=f"m{i}") for i in range(MAX_CHECKPOINT_MESSAGES - 2)]
        msgs.append(
            AIMessage(content="", id="ai_tc", tool_calls=[{"name": "scrape_company_branding", "args": {"website_url": "https://a.com"}, "id": "tc1"}])
        )
        msgs.append(ToolMessage(content="{}", name="scrape_company_branding", tool_call_id="tc1", id="tm1"))
        capped = add_bounded_messages(msgs, [HumanMessage(content=f"x{i}") for i in range(MAX_CHECKPOINT_MESSAGES - 1)])
        self.assertLessEqual(len(capped), MAX_CHECKPOINT_MESSAGES + 2)
        self.assertFalse(isinstance(capped[0], ToolMessage))

        # CanvasPanel multi-tab projection + PreviewPanel compatibility.
        bundle = _make_bundle().model_dump(mode="json")
        canvas = build_canvas_panel(
            {
                "active_tab": "banner",
                "selected_format": "MODERN_TECH",
                "active_bundle": bundle,
                "banner_url": "https://appwrite.test/b1",
                "export_bundle": {"share_links": {"whatsapp": "https://wa.me/1"}},
            }
        )
        self.assertEqual(canvas.active_tab, "banner")
        self.assertEqual(canvas.available_tabs, ["jd", "banner", "export"])
        self.assertEqual(build_preview_panel({"active_tab": "jd", "active_bundle": bundle}).mode, "jd")
        self.assertEqual(build_preview_panel({"active_tab": "none"}).mode, "none")

    def test_tenant_scope_fails_closed(self) -> None:
        ok_state = {"company_id": "c1", "user_id": "u1"}
        for bad_state, bad_cfg in (
            ({"company_id": None, "user_id": "u1"}, {"configurable": {"company_id": "c1", "user_id": "u1"}}),
            ({"company_id": "c1", "user_id": None}, {"configurable": {"company_id": "c1", "user_id": "u1"}}),
            (ok_state, {"configurable": {"user_id": "u1"}}),
            (ok_state, {"configurable": {"company_id": "c1"}}),
            (ok_state, {"configurable": {"company_id": "c2", "user_id": "u1"}}),
            (ok_state, {"configurable": {"company_id": "c1", "user_id": "u2"}}),
        ):
            with self.assertRaises(PermissionError):
                tools.assert_tenant_scope(bad_state, bad_cfg)

    async def test_update_generate_select_and_edit_jd_tools(self) -> None:
        # 1. update_job_details stores education + work_hour_flexibility and clears optional fields.
        cmd_u = tools.update_job_details_tool.func(
            tool_call_id="t1",
            state={"job_details": {"department": "Old", "title": "Python Dev"}},
            company_name="Devot AI",
            location="Kolkata",
            seniority_level=SeniorityLevelEnum.JUNIOR,
            education="B.Tech CS",
            work_hour_flexibility="Flexible 9-6",
            clear_fields=["department"],
        )
        p_u = _parse_tool_msg(cmd_u)
        self.assertTrue(p_u["ok"])
        self.assertEqual(p_u["missing_core_fields"], [])
        self.assertIsNone(cmd_u.update["job_details"]["department"])
        self.assertEqual(cmd_u.update["job_details"]["education"], "B.Tech CS")

        # Invalid salary range rejected.
        cmd_bad_sal = tools.update_job_details_tool.func(
            tool_call_id="t_sal",
            state={"job_details": {}},
            min_salary=500000,
            max_salary=300000,
        )
        self.assertFalse(_parse_tool_msg(cmd_bad_sal)["ok"])

        # Clearing salary_range also clears stale min_salary/max_salary; key_responsibilities is clearable.
        cmd_clr = tools.update_job_details_tool.func(
            tool_call_id="t_clr",
            state={"job_details": {"salary_range": "3-4 LPA", "min_salary": 300000, "max_salary": 400000, "key_responsibilities": ["Code"]}},
            clear_fields=["salary_range", "key_responsibilities"],
        )
        self.assertIsNone(cmd_clr.update["job_details"]["salary_range"])
        self.assertIsNone(cmd_clr.update["job_details"]["min_salary"])
        self.assertIsNone(cmd_clr.update["job_details"]["max_salary"])
        self.assertIsNone(cmd_clr.update["job_details"]["key_responsibilities"])

        # generate_jd_bundle stops immediately on timeout/provider error (no double stall).
        timeout_llm = MagicMock()
        timeout_llm.with_structured_output.return_value = SimpleNamespace(
            ainvoke=AsyncMock(side_effect=TimeoutError("slow"))
        )
        with patch.object(tools, "get_llm", return_value=timeout_llm):
            cmd_to = await tools.generate_jd_bundle_tool.coroutine(
                tool_call_id="t_to",
                state={"job_details": _make_bundle().job_details.model_dump(mode="json")},
            )
        self.assertFalse(_parse_tool_msg(cmd_to)["ok"])
        self.assertEqual(timeout_llm.with_structured_output.return_value.ainvoke.await_count, 1)

        # 2. generate_jd_bundle retries when knockout count != 5 and succeeds with exact 5 + 3 formats.
        bad_bundle = _make_bundle(question_count=2)
        good_bundle = _make_bundle(question_count=5)
        synth_llm = MagicMock()
        synth_llm.with_structured_output.return_value = SimpleNamespace(
            ainvoke=AsyncMock(side_effect=[bad_bundle, good_bundle])
        )
        with patch.object(tools, "get_llm", return_value=synth_llm):
            cmd_g = await tools.generate_jd_bundle_tool.coroutine(
                tool_call_id="t2",
                state={"job_details": good_bundle.job_details.model_dump(mode="json")},
                selected_format=JDFormatEnum.MODERN_TECH,
            )
        p_g = _parse_tool_msg(cmd_g)
        self.assertTrue(p_g["ok"])
        self.assertEqual(p_g["knockout_count"], 5)
        self.assertEqual(cmd_g.update["active_tab"], "jd")

        # 3. select_jd_format switches cleanly without LLM call.
        cmd_s = tools.select_jd_format_tool.func(
            tool_call_id="t3",
            state={
                "active_bundle": cmd_g.update["active_bundle"],
                "has_unsaved_format_edit": True,
            },
            selected_format=JDFormatEnum.CORPORATE_FORMAL,
        )
        self.assertEqual(cmd_s.update["selected_format"], "CORPORATE_FORMAL")
        self.assertIsNone(cmd_s.update["export_bundle"])
        self.assertIn("Previous text edits", _parse_tool_msg(cmd_s)["note"])

        # 4. edit_jd_draft validates normalized patch and flags stale banner.
        diff_res = tools.DiffEditResult(
            updated_fields={"location": "  Pune  ", "required_skills": [" Python ", "Docker", "python"]},
            content_html="<p>Updated</p>",
            content_markdown="Updated",
            summary="Moved to Pune.",
            word_count=20,
            changes=[tools.DiffItem(field_name="location", old_value="Bengaluru", new_value="Pune", diff_type="modified")],
            diff_summary="Moved to Pune.",
        )
        with patch.object(tools, "get_fast_llm", return_value=_fake_structured_llm(diff_res)):
            cmd_e = await tools.edit_jd_draft_tool.coroutine(
                tool_call_id="t4",
                state={
                    "job_details": good_bundle.job_details.model_dump(mode="json"),
                    "active_bundle": cmd_g.update["active_bundle"],
                    "selected_format": "MODERN_TECH",
                    "banner_url": "https://appwrite.test/b1",
                },
                instruction="Move to Pune and add Docker",
            )
        self.assertEqual(cmd_e.update["job_details"]["location"], "Pune")
        self.assertEqual(cmd_e.update["job_details"]["required_skills"], ["Python", "Docker"])
        self.assertIsNone(cmd_e.update["export_bundle"])
        self.assertTrue(cmd_e.update["is_banner_stale"])
        self.assertTrue(cmd_e.update["needs_new_scene"])

    async def test_branding_banner_export_and_persist_tools(self) -> None:
        # 1. font_family > 50 chars rejected by BannerToolInput.
        with self.assertRaises(ValidationError):
            BannerToolInput(branding_mode="SKIP", font_family="X" * 51)

        # 2. Scrape preserves uploaded logo_file_id explicitly and enforces MAX_SCRAPE_ATTEMPTS=2.
        fake_brand = BrandDetails(
            company_name="Microsoft",
            website_url="https://microsoft.com",
            logo_url="https://microsoft.com/logo.png",
            palette=BrandPalette(primary_color="#00A4EF"),
            is_scraped=True,
        )
        with patch.object(tools, "scrape_company_branding", AsyncMock(return_value=fake_brand)):
            cmd_sc = await tools.scrape_company_branding_tool.coroutine(
                tool_call_id="s1",
                state={"tool_attempts": 0, "brand_details": {"logo_file_id": "logos_u1", "company_name": "Old"}},
                website_url="https://microsoft.com",
            )
        self.assertTrue(_parse_tool_msg(cmd_sc)["kept_uploaded_logo"])
        self.assertEqual(cmd_sc.update["brand_details"]["logo_source"], "upload")
        self.assertEqual(cmd_sc.update["tool_attempts"], 1)

        cmd_cap = await tools.scrape_company_branding_tool.coroutine(
            tool_call_id="s2",
            state={"tool_attempts": tools.MAX_SCRAPE_ATTEMPTS, "brand_details": {}},
            website_url="https://acme.com",
        )
        self.assertFalse(_parse_tool_msg(cmd_cap)["ok"])

        # 2b. Failed scrape (HTTP 403 / is_scraped=False) must NOT leak default BrandPalette hex codes!
        failed_brand = BrandDetails(company_name="Ozen Mansion", website_url="https://theozencollection.com", is_scraped=False)
        with patch.object(tools, "scrape_company_branding", AsyncMock(return_value=failed_brand)):
            cmd_403 = await tools.scrape_company_branding_tool.coroutine(
                tool_call_id="s_403",
                state={"tool_attempts": 0, "brand_details": {}},
                website_url="https://theozencollection.com",
            )
        p_403 = _parse_tool_msg(cmd_403)
        self.assertFalse(p_403["ok"])
        self.assertNotIn("palette", p_403)
        self.assertNotIn("brand_details", cmd_403.update)

        # 3. render_job_banners: use_random_color bypasses scraped palette, scene_hint forces new scene & cleans old assets.
        bundle = _make_bundle()
        b_res = BannerRenderResult(image_bytes=b"a", primary_color="#11AA44", font_family="Poppins")
        s_res = SocialRenderResult(
            image_bytes=b"b", raw_scene_bytes=b"raw", primary_color="#11AA44", font_family="Poppins", scene_prompt="scene"
        )
        deleted: list[str] = []

        async def fake_delete(fid: str):
            deleted.append(fid)

        with patch.object(
            tools.banner_service,
            "generate_job_assets",
            AsyncMock(return_value=((b_res, _fake_stored("ban_2")), (s_res, _fake_stored("soc_2", "social")))),
        ) as gen_mock, patch.object(tools.storage_service, "download_file", AsyncMock(return_value=b"cached")), \
             patch.object(tools.storage_service, "delete_file", side_effect=fake_delete):
            cmd_r = await tools.render_job_banners_tool.coroutine(
                tool_call_id="r1",
                state={
                    "job_details": bundle.job_details.model_dump(mode="json"),
                    "brand_details": {"palette": {"primary_color": "#4285F4"}},
                    "banner_file_id": "ban_1",
                    "social_file_id": "soc_1",
                    "raw_scene_file_id": "raw_1",
                },
                branding_mode="SCRAPE",
                font_family="Poppins",
                use_random_color=True,
                scene_hint="luxury hotel reception lobby",
            )
        self.assertIsNone(gen_mock.call_args.kwargs["brand_color"])
        self.assertEqual(gen_mock.call_args.kwargs["scene_hint"], "luxury hotel reception lobby")
        self.assertIsNone(gen_mock.call_args.kwargs["cached_scene_bytes"])
        self.assertFalse(cmd_r.update["banner_input"]["use_random_color"])
        self.assertIsNone(cmd_r.update["banner_input"]["scene_hint"])
        self.assertEqual(cmd_r.update["active_tab"], "banner")
        self.assertIn("ban_1", deleted)
        self.assertIn("soc_1", deleted)

        # 4. build_export_pack prefers live state['job_details'] over stale bundle snapshot.
        stale_bundle = bundle.model_dump(mode="json")
        cmd_ex = tools.build_export_pack_tool.func(
            tool_call_id="ex1",
            state={
                "active_bundle": stale_bundle,
                "job_details": {**stale_bundle["job_details"], "location": "Pune"},
                "brand_details": {"website_url": "https://roozgar.ai"},
                "banner_url": "https://appwrite.test/ban_2",
            },
        )
        exported = cmd_ex.update["export_bundle"]
        self.assertNotIn("url", exported["json_ld"])
        self.assertIn("Pune", exported["share_links"]["whatsapp"])
        self.assertIn("x", exported["share_links"])
        self.assertEqual(cmd_ex.update["active_tab"], "export")

        # 5. save_and_publish_job: C1 transaction ownership + fail-closed rowcount + empty JD guard.
        conv_id, company_id, user_id = str(uuid4()), str(uuid4()), str(uuid4())
        save_state = {
            "conversation_id": conv_id,
            "company_id": company_id,
            "user_id": user_id,
            "selected_format": "MODERN_TECH",
            "active_bundle": bundle.model_dump(mode="json"),
            "job_details": bundle.job_details.model_dump(mode="json"),
            "banner_url": "https://appwrite.test/ban_2",
            "banner_file_id": "ban_2",
            "raw_scene_file_id": "raw_1",
        }
        # Missing db returns ok=False.
        cmd_nodb = await tools.save_and_publish_job_tool.coroutine(
            tool_call_id="sv0", state=save_state, config={"configurable": {"company_id": company_id, "user_id": user_id}}
        )
        self.assertFalse(_parse_tool_msg(cmd_nodb)["ok"])

        # Caller-owned transaction keeps raw_scene_file_id (no pre-commit delete).
        tx_db = _FakeAsyncDB(job_id=uuid4(), conv_rowcount=1, in_tx=True)
        with patch.object(tools.storage_service, "delete_file", AsyncMock()) as del_mock:
            cmd_tx = await tools.save_and_publish_job_tool.coroutine(
                tool_call_id="sv1",
                state=save_state,
                config={"configurable": {"company_id": company_id, "user_id": user_id, "db": tx_db}},
            )
            self.assertTrue(_parse_tool_msg(cmd_tx)["ok"])
            self.assertTrue(tx_db.flushed)
            self.assertEqual(cmd_tx.update["raw_scene_file_id"], "raw_1")
            del_mock.assert_not_awaited()

        # Owned transaction commits, rebuilds fresh export_bundle & deletes raw_scene_file_id post-commit.
        owned_db = _FakeAsyncDB(job_id=uuid4(), conv_rowcount=1, in_tx=False)
        with patch.object(tools.storage_service, "delete_file", AsyncMock()) as del_mock:
            cmd_own = await tools.save_and_publish_job_tool.coroutine(
                tool_call_id="sv2",
                state={**save_state, "export_bundle": {"share_links": {"stale": "old"}}},
                config={"configurable": {"company_id": company_id, "user_id": user_id, "db": owned_db}},
            )
            self.assertTrue(owned_db.began)
            self.assertIsNone(cmd_own.update["raw_scene_file_id"])
            self.assertNotIn("stale", cmd_own.update["export_bundle"]["share_links"])
            del_mock.assert_awaited_once_with("raw_1")

        # as_draft=True blocks silently downgrading an already-published COMPLETED job.
        cmd_downgrade = await tools.save_and_publish_job_tool.coroutine(
            tool_call_id="sv_dg",
            state={**save_state, "current_phase": PhaseEnum.COMPLETED.value},
            config={"configurable": {"company_id": company_id, "user_id": user_id, "db": owned_db}},
            as_draft=True,
        )
        self.assertFalse(_parse_tool_msg(cmd_downgrade)["ok"])

        # Bad conversation_id returns clean error instead of crashing.
        cmd_bad_cid = await tools.save_and_publish_job_tool.coroutine(
            tool_call_id="sv_cid",
            state={**save_state, "conversation_id": "not-a-uuid"},
            config={"configurable": {"company_id": company_id, "user_id": user_id, "db": owned_db}},
        )
        self.assertFalse(_parse_tool_msg(cmd_bad_cid)["ok"])

        # as_draft=True saves DRAFT, preserves current_phase & keeps raw_scene_file_id even on owned commit.
        draft_db = _FakeAsyncDB(job_id=uuid4(), conv_rowcount=1, in_tx=False)
        with patch.object(tools.storage_service, "delete_file", AsyncMock()) as del_mock:
            cmd_dr = await tools.save_and_publish_job_tool.coroutine(
                tool_call_id="sv_dr",
                state={**save_state, "current_phase": PhaseEnum.BANNER.value},
                config={"configurable": {"company_id": company_id, "user_id": user_id, "db": draft_db}},
                as_draft=True,
            )
            self.assertEqual(_parse_tool_msg(cmd_dr)["status"], "DRAFT")
            self.assertEqual(cmd_dr.update["current_phase"], PhaseEnum.BANNER.value)
            self.assertEqual(cmd_dr.update["raw_scene_file_id"], "raw_1")
            del_mock.assert_not_awaited()

        # as_draft=True before any JD exists responds safely (chat already auto-saved).
        cmd_early = await tools.save_and_publish_job_tool.coroutine(
            tool_call_id="sv_early",
            state={"company_id": company_id, "user_id": user_id, "conversation_id": conv_id},
            config={"configurable": {"company_id": company_id, "user_id": user_id, "db": draft_db}},
            as_draft=True,
        )
        self.assertTrue(_parse_tool_msg(cmd_early)["auto_saved_in_chat"])

        # Missing rowcount fails closed.
        class _NoRowcountDB(_FakeAsyncDB):
            async def execute(self, stmt):
                if "UPDATE conversations" in str(stmt):
                    return SimpleNamespace()
                return await super().execute(stmt)

        with self.assertRaises(PermissionError):
            await tools.save_and_publish_job_tool.coroutine(
                tool_call_id="sv3",
                state=save_state,
                config={"configurable": {"company_id": company_id, "user_id": user_id, "db": _NoRowcountDB(job_id=uuid4())}},
            )

    async def test_two_node_canvas_graph_runs_tool_loop_end_to_end(self) -> None:
        conv_id, company_id, user_id = str(uuid4()), str(uuid4()), str(uuid4())
        graph = build_recruiter_graph(checkpointer=InMemorySaver())
        cfg = {"configurable": {"thread_id": build_thread_id(company_id, conv_id), "company_id": company_id, "user_id": user_id}}

        call_update = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "update_job_details",
                    "args": {"title": "Python Intern", "company_name": "Devot AI", "location": "Kolkata"},
                    "id": "call_1",
                }
            ],
        )
        final_reply = AIMessage(content="Got it! What seniority level and experience range should this role have?")
        bound = MagicMock()
        bound.ainvoke = AsyncMock(side_effect=[call_update, final_reply])
        llm = MagicMock()
        llm.bind_tools = MagicMock(return_value=bound)

        with patch.object(nodes, "get_fast_llm", return_value=llm):
            out = await graph.ainvoke(
                {
                    "conversation_id": conv_id,
                    "company_id": company_id,
                    "user_id": user_id,
                    "user_name": "Suman",
                    "messages": [HumanMessage(content="Python Intern at Devot AI in Kolkata")],
                },
                cfg,
            )
        self.assertEqual(out["job_details"]["title"], "Python Intern")
        self.assertEqual(out["job_details"]["company_name"], "Devot AI")
        self.assertIn("seniority", out["bot_message"].lower())
        self.assertEqual(out.get("active_tab") or "none", "none")

        # canvas_agent_node handles provider outage gracefully & preserves parsed_doc_text.
        fail_bound = MagicMock()
        fail_bound.ainvoke = AsyncMock(side_effect=RuntimeError("all providers down"))
        fail_llm = MagicMock()
        fail_llm.bind_tools = MagicMock(return_value=fail_bound)
        with patch.object(nodes, "get_fast_llm", return_value=fail_llm):
            err_out = await nodes.canvas_agent_node(
                {
                    "company_id": company_id,
                    "user_id": user_id,
                    "parsed_doc_text": "keep me",
                    "messages": [HumanMessage(content="hi")],
                },
                cfg,
            )
        self.assertIn("temporary issue", err_out["bot_message"])
        self.assertNotIn("parsed_doc_text", err_out)


if __name__ == "__main__":
    unittest.main()
