"""Skills = reusable procedures (how to do a task), stored as Markdown in
skills/<name>/SKILL.md. They are deliberately separate from knowledge (what
is true about the application), which is retrieved per request by
sdlc_platform/services/knowledge.py."""
from functools import cache
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"


class SkillNotFoundError(FileNotFoundError):
    pass


@cache
def load_skill(name: str) -> str:
    path = SKILLS_DIR / name / "SKILL.md"
    if not path.is_file():
        raise SkillNotFoundError(f"Skill '{name}' not found at {path}")
    text = path.read_text(encoding="utf-8")
    # Strip YAML front matter -- metadata for humans/tools, not instructions.
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4:]
    return text.strip()


def list_skills() -> list[str]:
    return sorted(p.parent.name for p in SKILLS_DIR.glob("*/SKILL.md"))
