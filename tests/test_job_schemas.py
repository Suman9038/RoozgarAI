import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from pydantic import ValidationError

from app.schemas.enums import (
    EmploymentTypeEnum,
    JDFormatEnum,
    JobStatusEnum,
    QuestionTypeEnum,
    SeniorityLevelEnum,
    WorkArrangementEnum,
)
from app.schemas.job_schemas import (
    CompleteJobBundle,
    JobDescriptionDraft,
    JobDetails,
    JobRecordCreate,
    JobRecordResponse,
    JobRecordUpdate,
    JobTags,
    KnockoutCriteria,
    KnockoutQuestion,
)


def _sample_draft(fmt: JDFormatEnum = JDFormatEnum.MODERN_TECH) -> JobDescriptionDraft:
    return JobDescriptionDraft(
        format_style=fmt,
        title="Backend Engineer",
        content_html="<p>Build APIs</p>",
        content_markdown="## Build APIs",
        summary="Python FastAPI role",
        word_count=20,
    )


def _sample_details(**overrides) -> JobDetails:
    data = {
        "title": "Backend Engineer",
        "company_name": "RoozgarAI",
        "location": "Bengaluru",
        "seniority_level": SeniorityLevelEnum.MID,
    }
    data.update(overrides)
    return JobDetails(**data)


class TestJobSchemas(unittest.TestCase):
    def test_empty_and_whitespace_title_location_and_currency_rejected(self) -> None:
        for bad in ("", "   \t  "):
            with self.assertRaises(ValidationError):
                _sample_details(title=bad)
            with self.assertRaises(ValidationError):
                _sample_details(location=bad)
            with self.assertRaises(ValidationError):
                _sample_details(currency=bad)

    def test_job_record_create_requires_seniority_level(self) -> None:
        with self.assertRaises(ValidationError):
            JobRecordCreate(
                conversation_id=uuid4(),
                title="API Engineer",
                company_name="RoozgarAI",
                location="Remote",
                job_description_html="<p>x</p>",
                job_description_md="x",
            )
        rec = JobRecordCreate(
            conversation_id=uuid4(),
            title="API Engineer",
            company_name="RoozgarAI",
            location="Remote",
            seniority_level=SeniorityLevelEnum.MID,
            job_description_html="<p>x</p>",
            job_description_md="x",
        )
        self.assertEqual(rec.seniority_level, SeniorityLevelEnum.MID)

    def test_negative_salary_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            _sample_details(min_salary=-1)
        with self.assertRaises(ValidationError):
            _sample_details(max_salary=-100)

    def test_min_salary_greater_than_max_salary_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            _sample_details(min_salary=2500000, max_salary=1500000)

    def test_required_company_name_and_seniority_and_whitespace_create(self) -> None:
        with self.assertRaises(ValidationError):
            JobDetails(title="Backend Engineer", location="Bengaluru", seniority_level=SeniorityLevelEnum.MID)
        with self.assertRaises(ValidationError):
            JobDetails(title="Backend Engineer", company_name="RoozgarAI", location="Bengaluru")
        with self.assertRaises(ValidationError):
            JobDetails(title="Backend Engineer", company_name="   ", location="Bengaluru", seniority_level=SeniorityLevelEnum.MID)
        with self.assertRaises(ValidationError):
            JobRecordCreate(
                conversation_id=uuid4(),
                title="   ",
                company_name="RoozgarAI",
                location="Remote",
                seniority_level=SeniorityLevelEnum.MID,
                job_description_html="<p>x</p>",
                job_description_md="x",
            )

    def test_job_details_list_normalization(self) -> None:
        d = _sample_details(required_skills=["  Python ", "FastAPI", "python"])
        self.assertEqual(d.required_skills, ["Python", "FastAPI"])
        with self.assertRaises(ValidationError):
            _sample_details(required_skills=["Python", "   "])

    def test_optional_job_details_and_defaults(self) -> None:
        d1 = _sample_details(title="  Python Engineer  ", location="  Pune  ")
        d2 = _sample_details()
        self.assertEqual(d1.title, "Python Engineer")
        self.assertEqual(d1.location, "Pune")
        self.assertEqual(d1.company_name, "RoozgarAI")
        self.assertEqual(d1.seniority_level, SeniorityLevelEnum.MID)
        self.assertIsNone(d1.department)
        self.assertIsNone(d1.experience_years)
        self.assertIsNone(d1.min_salary)
        self.assertIsNone(d1.max_salary)
        self.assertIsNone(d1.company_culture)
        self.assertEqual(d1.work_arrangement, WorkArrangementEnum.REMOTE)
        self.assertEqual(d1.employment_type, EmploymentTypeEnum.FULL_TIME)
        self.assertEqual(d1.salary_range, "Not Disclosed")
        self.assertEqual(d1.currency, "INR")
        d1.required_skills.append("Python")
        self.assertEqual(d2.required_skills, [])
        self.assertTrue(JobDetails.model_config.get("from_attributes"))

    def test_all_four_knockout_question_types(self) -> None:
        q_bool = KnockoutQuestion(question="Authorized to work?", question_type="boolean", ideal_answer="yes")
        self.assertEqual(q_bool.question_type, QuestionTypeEnum.BOOLEAN)
        self.assertEqual(q_bool.ideal_answer, "Yes")
        self.assertEqual(q_bool.options, [])
        with self.assertRaises(ValidationError):
            KnockoutQuestion(question="Authorized?", question_type="boolean", ideal_answer="Maybe")

        q_text = KnockoutQuestion(question="Describe your system design.", question_type="text")
        self.assertEqual(q_text.question_type, QuestionTypeEnum.TEXT)
        self.assertIsNone(q_text.ideal_answer)
        self.assertEqual(q_text.options, [])

        q_single = KnockoutQuestion(
            question="Primary language?",
            question_type=QuestionTypeEnum.SINGLE_CHOICE,
            options=["  Python ", "Go", "Rust"],
            ideal_answer="python",
        )
        self.assertEqual(q_single.options, ["Python", "Go", "Rust"])
        self.assertEqual(q_single.ideal_answer, "Python")
        with self.assertRaises(ValidationError):
            KnockoutQuestion(
                question="Primary language?",
                question_type=QuestionTypeEnum.SINGLE_CHOICE,
                options=["Python", "Go"],
                ideal_answer="Java",
            )

        q_multi = KnockoutQuestion(
            question="Select clouds used",
            question_type=QuestionTypeEnum.MULTIPLE_CHOICE,
            options=["AWS", "GCP", " aws "],
            ideal_answer="gcp, aws, GCP",
        )
        self.assertEqual(q_multi.options, ["AWS", "GCP"])
        self.assertEqual(q_multi.ideal_answer, "GCP, AWS")
        with self.assertRaises(ValidationError):
            KnockoutQuestion(
                question="Select clouds used",
                question_type=QuestionTypeEnum.MULTIPLE_CHOICE,
                options=["AWS", "GCP"],
                ideal_answer="AWS, Azure",
            )

        q_multi_list = KnockoutQuestion(
            question="Select stack",
            question_type=QuestionTypeEnum.MULTIPLE_CHOICE,
            options=["Python, FastAPI", "PostgreSQL, Redis"],
            ideal_answer=["  python, fastapi ", "POSTGRESQL, REDIS", "python, fastapi"],
        )
        self.assertEqual(q_multi_list.ideal_answer, ["Python, FastAPI", "PostgreSQL, Redis"])

        q_multi_comma_opt = KnockoutQuestion(
            question="Select stack",
            question_type=QuestionTypeEnum.MULTIPLE_CHOICE,
            options=["Python, FastAPI", "Go"],
            ideal_answer="python, fastapi",
        )
        self.assertEqual(q_multi_comma_opt.ideal_answer, "Python, FastAPI")

        with self.assertRaises(ValidationError):
            KnockoutQuestion(question="Bad type?", question_type="dropdown")

    def test_choice_options_rules_duplicate_and_empty_rejection(self) -> None:
        # Choice question needs at least 2 unique non-empty options.
        with self.assertRaises(ValidationError):
            KnockoutQuestion(question="Pick one", question_type="single_choice", options=["Only one"])
        with self.assertRaises(ValidationError):
            KnockoutQuestion(question="Pick one", question_type="single_choice", options=["Python", "  python  "])
        with self.assertRaises(ValidationError):
            KnockoutQuestion(question="Pick one", question_type="multiple_choice", options=["Python", "   ", "Go"])
        # BOOLEAN and TEXT must not have options.
        with self.assertRaises(ValidationError):
            KnockoutQuestion(question="Yes/no?", question_type="boolean", options=["Yes", "No"])
        with self.assertRaises(ValidationError):
            KnockoutQuestion(question="Tell us more", question_type="text", options=["A", "B"])

    def test_empty_screening_criteria_rejected_trimmed_and_deduplicated(self) -> None:
        criteria = KnockoutCriteria(
            must_have_qualifications=["  3+ years Python  ", "3+ YEARS PYTHON"],
            technical_filters=[" FastAPI ", "fastapi"],
            disqualifiers=[" No relocation ", "no relocation"],
            screening_questions=[
                KnockoutQuestion(question="SQL experience?", question_type="text"),
                KnockoutQuestion(question="  sql experience? ", question_type="text"),
                KnockoutQuestion(question="SQL experience?", question_type="boolean", ideal_answer="Yes"),
            ],
        )
        self.assertEqual(criteria.must_have_qualifications, ["3+ years Python"])
        self.assertEqual(criteria.technical_filters, ["FastAPI"])
        self.assertEqual(criteria.disqualifiers, ["No relocation"])
        self.assertEqual(len(criteria.screening_questions), 2)
        for field in ("must_have_qualifications", "technical_filters", "disqualifiers"):
            with self.assertRaises(ValidationError):
                KnockoutCriteria(**{field: ["Valid", "   "]})

    def test_empty_jd_content_and_negative_word_count_rejected(self) -> None:
        for field in ("title", "content_html", "content_markdown", "summary"):
            kwargs = {
                "format_style": JDFormatEnum.MODERN_TECH,
                "title": "Role",
                "content_html": "<p>x</p>",
                "content_markdown": "x",
                "summary": "sum",
            }
            kwargs[field] = "   "
            with self.assertRaises(ValidationError):
                JobDescriptionDraft(**kwargs)

        with self.assertRaises(ValidationError):
            JobDescriptionDraft(
                format_style=JDFormatEnum.MODERN_TECH,
                title="Role",
                content_html="<p>x</p>",
                content_markdown="x",
                summary="sum",
                word_count=-1,
            )
        self.assertIsNotNone(_sample_draft().generated_at.tzinfo)

    def test_job_tags_non_empty_and_dedup_validation(self) -> None:
        tags = JobTags(
            seniority_badge=" Mid ",
            tech_stack_badges=[" Python ", "FastAPI", "python", "FASTAPI"],
            industry_category=" Tech ",
            role_type_badge=" Full-Time ",
        )
        self.assertEqual(tags.seniority_badge, "Mid")
        self.assertEqual(tags.tech_stack_badges, ["Python", "FastAPI"])
        with self.assertRaises(ValidationError):
            JobTags(seniority_badge=" ", industry_category="Tech", role_type_badge="Full-Time")
        with self.assertRaises(ValidationError):
            JobTags(
                seniority_badge="Mid",
                tech_stack_badges=["Python", "   "],
                industry_category="Tech",
                role_type_badge="Full-Time",
            )

    def test_job_record_update_omitted_and_explicit_null_handling(self) -> None:
        patch = JobRecordUpdate(title="  Lead Engineer  ")
        self.assertEqual(patch.model_dump(exclude_unset=True), {"title": "Lead Engineer"})
        with self.assertRaises(ValidationError):
            JobRecordUpdate(title="   ")
        with self.assertRaises(ValidationError):
            JobRecordUpdate(title=None)
        with self.assertRaises(ValidationError):
            JobRecordUpdate(location=None)
        with self.assertRaises(ValidationError):
            JobRecordUpdate(job_description_html=None)
        clear_patch = JobRecordUpdate(department=None, salary_range=None)
        self.assertEqual(clear_patch.model_dump(exclude_unset=True), {"department": None, "salary_range": None})

    def test_complete_bundle_serialization_and_langgraph_validation(self) -> None:
        # Simulates LangGraph merging extracted dicts then validating with JobDetails.
        merged = {
            "title": "Data Engineer",
            "company_name": "RoozgarAI",
            "location": "Hyderabad",
            "seniority_level": SeniorityLevelEnum.MID.value,
        }
        details = JobDetails.model_validate(merged)
        draft = _sample_draft()
        bundle = CompleteJobBundle(
            job_details=details,
            draft_jd=draft,
            available_formats={JDFormatEnum.MODERN_TECH.value: draft},
            knockout_criteria=KnockoutCriteria(
                screening_questions=[KnockoutQuestion(question="SQL experience?", question_type="text")]
            ),
            tags=JobTags(seniority_badge="Mid", industry_category="Data", role_type_badge="Full-Time"),
        )
        raw_json = bundle.model_dump_json()
        restored = CompleteJobBundle.model_validate(json.loads(raw_json))
        self.assertEqual(restored.draft_jd.format_style, JDFormatEnum.MODERN_TECH)
        self.assertEqual(restored.job_details.seniority_level, SeniorityLevelEnum.MID)

        with self.assertRaises(ValidationError):
            CompleteJobBundle(
                job_details=details,
                draft_jd=_sample_draft(JDFormatEnum.STARTUP_STORY),
                available_formats={JDFormatEnum.MODERN_TECH.value: draft},
                knockout_criteria=KnockoutCriteria(),
                tags=JobTags(seniority_badge="Mid", industry_category="Data", role_type_badge="Full-Time"),
            )

    def test_job_record_response_orm_serialization(self) -> None:
        now = datetime.now(timezone.utc)
        orm_obj = SimpleNamespace(
            id=uuid4(),
            conversation_id=uuid4(),
            company_id=uuid4(),
            created_by=uuid4(),
            title="Senior Python Engineer",
            department="Engineering",
            company_name="RoozgarAI",
            location="Bengaluru",
            work_arrangement="HYBRID",
            employment_type="FULL_TIME",
            seniority_level="SENIOR",
            salary_range="18-25 LPA",
            selected_format="MODERN_TECH",
            job_description_html="<p>Role</p>",
            job_description_md="Role",
            job_details_json={"title": "Senior Python Engineer"},
            knockout_criteria_json=None,
            tags_json={"industry_category": "Tech"},
            status="DRAFT",
            created_at=now,
            updated_at=now,
        )
        resp = JobRecordResponse.model_validate(orm_obj)
        self.assertEqual(resp.status, JobStatusEnum.DRAFT)
        self.assertEqual(resp.selected_format, JDFormatEnum.MODERN_TECH)


if __name__ == "__main__":
    unittest.main()
