from config.settings import settings

# Work types/teams -> default assignee accountId from settings. Read at call
# time (not import time) so configuration changes and tests take effect.
_TEAM_SETTING = {
    "design": "jira_assignee_design",
    "frontend": "jira_assignee_frontend",
    "backend": "jira_assignee_backend",
    "data": "jira_assignee_backend",
    "integration": "jira_assignee_integration",
    "qa": "jira_assignee_qa",
    "devops": "jira_assignee_devops",
    "android": "jira_assignee_mobile",
    "ios": "jira_assignee_mobile",
    "mobile": "jira_assignee_mobile",
}


def resolve_assignee(work_type: str):
    attribute = _TEAM_SETTING.get(work_type)
    return (getattr(settings, attribute, "") or None) if attribute else None
