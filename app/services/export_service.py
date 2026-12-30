import json
import math
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlparse

from pydantic import BaseModel, Field

from app.models.job_banner import JobBanner
from app.models.job_record import JobRecord
from app.schemas.enums import EmploymentTypeEnum, WorkArrangementEnum

# Google for Jobs expects CONTRACTOR / INTERN rather than our internal enum names.
_SCHEMA_EMPLOYMENT_TYPE: dict[str, str] = {
    EmploymentTypeEnum.FULL_TIME.value: "FULL_TIME",
    EmploymentTypeEnum.PART_TIME.value: "PART_TIME",
    EmploymentTypeEnum.CONTRACT.value: "CONTRACTOR",
    EmploymentTypeEnum.INTERNSHIP.value: "INTERN",
}


class ExportBundle(BaseModel):
    """Ready-to-share organic export payload returned by API and chat export node."""

    json_ld: dict[str, Any]
    json_ld_script: str
    share_links: dict[str, str] = Field(default_factory=dict)
    markdown: str
    html: str
    banner_url: str | None = None
    social_image_url: str | None = None


def _validate_http_url(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return cleaned
    return None


def _parse_positive_amount(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    amount = float(value)
    if not math.isfinite(amount) or amount <= 0:
        return None
    return amount


def _build_base_salary(job: JobRecord) -> dict[str, Any] | None:
    details = job.job_details_json or {}
    raw_min = details.get("min_salary")
    raw_max = details.get("max_salary")
    min_sal = _parse_positive_amount(raw_min) if raw_min is not None else None
    max_sal = _parse_positive_amount(raw_max) if raw_max is not None else None
    if (raw_min is not None and min_sal is None) or (raw_max is not None and max_sal is None):
        return None
    if min_sal is None and max_sal is None:
        return None
    if min_sal is not None and max_sal is not None and min_sal > max_sal:
        return None

    value: dict[str, Any] = {"@type": "QuantitativeValue", "unitText": "YEAR"}
    if min_sal is not None and max_sal is not None:
        value["minValue"] = min_sal
        value["maxValue"] = max_sal
    else:
        value["value"] = min_sal if min_sal is not None else max_sal

    currency = str(details.get("currency") or "INR").strip().upper()[:3]
    return {"@type": "MonetaryAmount", "currency": currency, "value": value}


def _build_hiring_org(job: JobRecord, logo_url: str | None) -> dict[str, Any]:
    org: dict[str, Any] = {"@type": "Organization", "name": job.company_name}
    safe_logo = _validate_http_url(logo_url)
    if safe_logo:
        org["logo"] = safe_logo
    return org


def _build_location_fields(job: JobRecord) -> dict[str, Any]:
    if job.work_arrangement == WorkArrangementEnum.REMOTE.value:
        return {"jobLocationType": "TELECOMMUTE"}
    return {
        "jobLocation": {
            "@type": "Place",
            "address": {"@type": "PostalAddress", "addressLocality": job.location},
        }
    }


def _build_share_text(job: JobRecord) -> str:
    return f"We're hiring: {job.title} at {job.company_name} ({job.location}). Apply now!"


def render_jsonld_script_tag(payload: dict[str, Any]) -> str:
    """Serialize JSON-LD safely for HTML embedding (prevents </script> breakout XSS)."""
    raw = (
        json.dumps(payload, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    return f'<script type="application/ld+json">{raw}</script>'


class ExportService:
    """Generates Google for Jobs JSON-LD, 1-click social share links, and export bundles."""

    def build_job_posting_jsonld(
        self,
        job: JobRecord,
        banner: JobBanner | None = None,
        apply_url: str | None = None,
        company_logo_url: str | None = None,
    ) -> dict[str, Any]:
        posted_dt = job.created_at or datetime.now(timezone.utc)
        date_posted = posted_dt.astimezone(timezone.utc).date().isoformat()

        payload: dict[str, Any] = {
            "@context": "https://schema.org",
            "@type": "JobPosting",
            "title": job.title,
            "description": job.job_description_html,
            "datePosted": date_posted,
            "employmentType": _SCHEMA_EMPLOYMENT_TYPE.get(job.employment_type, "FULL_TIME"),
            "hiringOrganization": _build_hiring_org(job, company_logo_url),
        }
        payload.update(_build_location_fields(job))

        salary = _build_base_salary(job)
        if salary:
            payload["baseSalary"] = salary

        safe_apply = _validate_http_url(apply_url)
        if safe_apply:
            payload["url"] = safe_apply

        image_url = _validate_http_url(
            (banner.social_image_url or banner.banner_url) if banner else None
        )
        if image_url:
            payload["image"] = image_url

        return payload

    def build_share_links(self, job: JobRecord, job_url: str | None) -> dict[str, str]:
        text = _build_share_text(job)
        safe_url = _validate_http_url(job_url)
        if not safe_url:
            encoded_text = quote(text, safe="")
            return {
                "x": f"https://twitter.com/intent/tweet?text={encoded_text}",
                "whatsapp": f"https://wa.me/?text={encoded_text}",
            }

        encoded_url = quote(safe_url, safe="")
        encoded_text = quote(text, safe="")
        encoded_whatsapp = quote(f"{text} {safe_url}", safe="")
        return {
            "linkedin": f"https://www.linkedin.com/sharing/share-offsite/?url={encoded_url}",
            "x": f"https://twitter.com/intent/tweet?text={encoded_text}&url={encoded_url}",
            "whatsapp": f"https://wa.me/?text={encoded_whatsapp}",
        }

    def build_export_bundle(
        self,
        job: JobRecord,
        banner: JobBanner | None = None,
        job_url: str | None = None,
        company_logo_url: str | None = None,
    ) -> ExportBundle:
        json_ld = self.build_job_posting_jsonld(
            job=job,
            banner=banner,
            apply_url=job_url,
            company_logo_url=company_logo_url,
        )
        return ExportBundle(
            json_ld=json_ld,
            json_ld_script=render_jsonld_script_tag(json_ld),
            share_links=self.build_share_links(job=job, job_url=job_url),
            markdown=job.job_description_md,
            html=job.job_description_html,
            banner_url=_validate_http_url(banner.banner_url) if banner else None,
            social_image_url=_validate_http_url(banner.social_image_url) if banner else None,
        )


export_service = ExportService()
