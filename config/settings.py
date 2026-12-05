import os

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    #APPLICATION
    app_name:str="Agentic_SDLC"
    app_env:str="development"
    log_level:str="INFO"
    #LLM
    openai_API_Key:str=""
    gemini_api_key:str=""
    # Provider abstraction (ai_agents/llm/provider.py). "gemini" keeps the
    # existing behaviour; "openai_compatible" points the same Agents-SDK code
    # at any Chat-Completions-compatible endpoint (llm_base_url/llm_api_key).
    llm_provider:str="gemini"
    llm_model:str=""          # empty -> provider default (gemini-3.6-flash)
    llm_light_model:str=""    # empty -> provider default (gemini-3.5-flash-lite)
    llm_base_url:str=""
    llm_api_key:str=""
    #RAG/VECTOR DATABASE
    qdrant_url:str=""
    qdrant_api_key:str=""
    #JIRA
    jira_base_url:str=""
    jira_email:str=""
    jira_api_token:str=""
    jira_project_key:str=""
    #JIRA ASSIGNEES (per-work-type default assignee accountId; see ai_agents/jira/assignee_resolver.py)
    jira_assignee_design:str=""
    jira_assignee_frontend:str=""
    jira_assignee_backend:str=""
    jira_assignee_integration:str=""
    jira_assignee_qa:str=""
    jira_assignee_devops:str=""
    jira_assignee_mobile:str=""
    #FIGMA (official Figma MCP server only -- see integrations/figma/mcp/)
    figma_mcp_url:str="https://mcp.figma.com/mcp"
    # Optional pre-issued bearer token; normally empty and the OAuth token
    # from `python -m integrations.figma.mcp.login` (stored below) is used.
    figma_mcp_access_token:str=""
    figma_mcp_token_file:str="~/.sdlc-platform/figma_mcp_oauth.json"
    # Loopback port for every MCP OAuth login (python -m integrations.mcp.login <server>).
    mcp_callback_port:int=8799
    #ATLASSIAN (official Atlassian Remote MCP: Jira + Bitbucket -- see integrations/mcp/)
    atlassian_mcp_url:str="https://mcp.atlassian.com/v2/mcp"
    atlassian_mcp_access_token:str=""
    atlassian_mcp_token_file:str="~/.sdlc-platform/atlassian_mcp_oauth.json"
    # Site id or hostname (e.g. fundsindia.atlassian.net). Empty = derived from JIRA_BASE_URL,
    # else the first site returned by getAccessibleAtlassianResources.
    atlassian_cloud_id:str=""
    # auto = MCP when the Atlassian MCP login exists, otherwise REST credentials.
    jira_transport:str="auto"        # auto | mcp | rest
    bitbucket_transport:str="auto"   # auto | mcp | rest  (MCP: code reads; writes need REST until mapped)
    bitbucket_default_branch:str="main"
    # Design file that receives generated feature pages (one page per design
    # version). If empty, a new file per feature is created in figma_plan_key.
    figma_target_file_key:str=""
    figma_plan_key:str=""  # e.g. team::123 or organization::123 (see Figma MCP whoami)
    # Comma-separated file keys holding the existing design system / current
    # app screens -- read through MCP for tokens + components.
    figma_design_system_file_keys:str=""
    # Design types (web, mobile) that must be approved before a feature counts
    # as completed. Each type is generated, revised and approved independently.
    design_required_types:str="web,mobile"
    #API SERVER
    api_port:int=8787
    #WEB PLATFORM
    # SQLAlchemy URL of the platform's system-of-record database.
    database_url:str="postgresql+psycopg://localhost/sdlc_platform"
    # "postgres" (durable, default) or "memory" (tests only).
    workflow_checkpointer:str="postgres"
    # Comma-separated "user_id:role1|role2:token" entries. Roles: pm, tech_lead,
    # designer, admin. Approval APIs check these roles.
    platform_api_tokens:str=""
    # Development-only escape hatch: when no tokens are configured AND
    # app_env == "development", requests run as a local dev admin.
    platform_dev_auth:bool=True
    web_allowed_origins:str="http://localhost:5173,http://127.0.0.1:5173"
    upload_dir:str="data/uploads"
    max_upload_bytes:int=10_000_000
    #REPOSITORY PROVIDER (integrations/repository/)
    repo_provider:str="bitbucket"
    bitbucket_workspace:str=""
    bitbucket_username:str=""      # Atlassian account email (API token) or username (app password)
    bitbucket_api_token:str=""     # API token or app password
    bitbucket_repositories:str=""  # comma-separated repo slugs analysed for application context
    # Writes (branch/commit/PR) are refused unless explicitly enabled.
    repo_write_enabled:bool=False
    model_config = SettingsConfigDict(
        # SDLC_ENV_FILE lets tests/CI point at another file (or none) -- also
        # the workaround when the project's .env is an iCloud placeholder.
        env_file=os.getenv("SDLC_ENV_FILE", ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @staticmethod
    def csv(value: str) -> list[str]:
        return [item.strip() for item in (value or "").split(",") if item.strip()]


settings=Settings()
