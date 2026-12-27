from langchain_core.tools import tool
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel, Field

from app.schemas.banner_schemas import BannerToolInput
from app.services.scraper_service import scrape_company_branding


class ScrapeBrandingInput(BaseModel):
    website_url: str = Field(
        ...,
        min_length=4,
        description="Public company website URL (e.g. https://acme.com) to extract logo and brand colors.",
    )


@tool("scrape_company_branding", args_schema=ScrapeBrandingInput)
async def scrape_company_branding_tool(website_url: str) -> dict:
    """Fetch company name, logo URL, brand hex colors, and font hints from a public website."""
    brand = await scrape_company_branding(website_url)
    return brand.model_dump(mode="json", exclude_none=True)


# Schema-only tool: when banner_agent_node emits this call, route directly to render_banner_node
# using tool_calls[0]["args"] instead of looping through ToolNode (saves 1 LLM call per banner).
@tool("prepare_banner_config", args_schema=BannerToolInput)
def prepare_banner_config_schema(**kwargs) -> dict:
    """Start rendering banners once branding mode, optional #RRGGBB color, and Google Font are ready."""
    return BannerToolInput(**kwargs).model_dump(mode="json")


# Only scrape_company_branding_tool executes inside LangGraph ToolNode.
banner_tool_node = ToolNode([scrape_company_branding_tool])
BANNER_BOUND_TOOLS = [scrape_company_branding_tool, prepare_banner_config_schema]
