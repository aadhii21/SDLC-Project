"""Test wiring: real PostgreSQL test database, real approval engine, real
LangGraph graph/runner and real API -- fakes only at the LLM, Jira HTTP and
Figma MCP transport boundaries."""
import os

# Must be set before config.settings is imported anywhere.
os.environ["SDLC_ENV_FILE"] = "/nonexistent/.env"  # never read the developer's .env in tests
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://localhost/sdlc_platform_test")
os.environ["WORKFLOW_CHECKPOINTER"] = "memory"
os.environ["PLATFORM_API_TOKENS"] = "pm1:pm:pm-token,lead1:tech_lead:lead-token,des1:designer:des-token,viewer1:viewer:viewer-token"
os.environ["QDRANT_URL"] = ""
os.environ["GEMINI_API_KEY"] = ""
os.environ["APP_ENV"] = "test"
# Never pick up a developer's real MCP logins; transports are chosen explicitly per test.
os.environ["JIRA_TRANSPORT"] = "rest"
os.environ["BITBUCKET_TRANSPORT"] = "rest"
os.environ["ATLASSIAN_MCP_TOKEN_FILE"] = "/nonexistent/atlassian.json"
os.environ["FIGMA_MCP_TOKEN_FILE"] = "/nonexistent/figma.json"

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from ai_agents.jira import client as jira_client  # noqa: E402
from ai_agents.llm import set_llm  # noqa: E402
from config.settings import settings  # noqa: E402
from integrations.figma.service import FigmaDesignService, set_figma_service  # noqa: E402
from sdlc_platform.db import base as db_base  # noqa: E402
from sdlc_platform.db.base import Base  # noqa: E402
from sdlc_platform.services import auth  # noqa: E402
from tests.fakes import FakeFigmaMCP, FakeJira, FakeLLM  # noqa: E402

PM = {"Authorization": "Bearer pm-token"}
LEAD = {"Authorization": "Bearer lead-token"}
DESIGNER = {"Authorization": "Bearer des-token"}
VIEWER = {"Authorization": "Bearer viewer-token"}


@pytest.fixture(scope="session")
def engine():
    engine = db_base.configure(settings.database_url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_db(engine):
    tables = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    auth.reset_tokens_cache()
    yield


@pytest.fixture
def llm():
    fake = FakeLLM()
    set_llm(fake)
    yield fake
    set_llm(None)


@pytest.fixture
def jira(monkeypatch):
    fake = FakeJira()
    monkeypatch.setattr(jira_client, "jira_post", fake.post)
    monkeypatch.setattr(jira_client, "jira_get", fake.get)
    for name, value in {"jira_base_url": "https://example.atlassian.net", "jira_email": "bot@example.com",
                        "jira_api_token": "x", "jira_project_key": "FI"}.items():
        monkeypatch.setattr(settings, name, value)
    return fake


@pytest.fixture
def figma(monkeypatch):
    fake = FakeFigmaMCP()
    monkeypatch.setattr(settings, "figma_target_file_key", "AbCdEfGhIjKlMnOpQrStUv12")
    monkeypatch.setattr(settings, "figma_design_system_file_keys", "DsDsDsDsDsDsDsDsDsDsDs99")
    set_figma_service(FigmaDesignService(client=fake))
    yield fake
    set_figma_service(None)


@pytest.fixture
async def runner():
    from langgraph.checkpoint.memory import InMemorySaver

    from sdlc_platform.workflow.runner import runner as shared

    await shared.setup(InMemorySaver())
    shared._tasks.clear()
    yield shared


@pytest.fixture
async def client(runner):
    from sdlc_platform.api.app import create_app

    app = create_app(manage_runner=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c
