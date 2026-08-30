from pathlib import Path

from agent_skill_lab.config import parse_frontmatter
from agent_skill_lab.validator import referenced_paths, validate_skill


def write_skill(tmp_path: Path, body: str) -> Path:
    skill = tmp_path / "my-skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text(body, encoding="utf-8")
    return skill


def test_parse_frontmatter_reads_mapping():
    data, body = parse_frontmatter("---\nname: x\ndescription: y\n---\nhello\n")
    assert data == {"name": "x", "description": "y"}
    assert body.strip() == "hello"


def test_parse_frontmatter_without_block_returns_empty():
    data, body = parse_frontmatter("no frontmatter here")
    assert data == {}
    assert body == "no frontmatter here"


def test_valid_skill_passes(tmp_path):
    skill = write_skill(
        tmp_path,
        "---\nname: my-skill\ndescription: Does a specific thing when asked.\n---\n\nBody text.\n",
    )
    report = validate_skill(skill)
    assert report.passed


def test_missing_description_fails(tmp_path):
    skill = write_skill(tmp_path, "---\nname: my-skill\n---\n\nBody.\n")
    report = validate_skill(skill)
    assert not report.passed


def test_placeholder_description_fails(tmp_path):
    skill = write_skill(
        tmp_path, "---\nname: my-skill\ndescription: REPLACE-ME - fill me in\n---\n\nBody.\n"
    )
    report = validate_skill(skill)
    assert not report.passed


def test_missing_linked_file_fails(tmp_path):
    skill = write_skill(
        tmp_path,
        "---\nname: my-skill\ndescription: Real description here.\n---\n\nSee [guide](docs/guide.md).\n",
    )
    report = validate_skill(skill)
    assert not report.passed
    assert any("docs/guide.md" in c.message for c in report.errors)


def test_present_linked_file_passes(tmp_path):
    skill = write_skill(
        tmp_path,
        "---\nname: my-skill\ndescription: Real description here.\n---\n\nSee [guide](docs/guide.md).\n",
    )
    (skill / "docs").mkdir()
    (skill / "docs" / "guide.md").write_text("hi", encoding="utf-8")
    assert validate_skill(skill).passed


def test_referenced_paths_ignores_urls():
    refs = referenced_paths("[site](https://example.com) and [doc](refs/a.md) and `b.py`")
    assert refs == ["refs/a.md", "b.py"]
