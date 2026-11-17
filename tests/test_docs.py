"""Документация — часть продукта: эти тесты не дают ей отстать от кода."""
import re
from pathlib import Path

from app import __version__
from app.generators import CATEGORIES

ROOT = Path(__file__).resolve().parent.parent
RU = (ROOT / "web/static/help/guide.ru.md").read_text(encoding="utf-8")
EN = (ROOT / "web/static/help/guide.en.md").read_text(encoding="utf-8")


def structure(md: str) -> list[int]:
    return [len(m.group(1)) for m in re.finditer(r"^(#{1,3}) ", md, re.M)]


def test_user_guide_has_the_same_structure_in_both_languages():
    assert structure(RU) == structure(EN) and len(structure(RU)) > 10
    assert len(re.findall(r"^\|", RU, re.M)) == len(re.findall(r"^\|", EN, re.M))      # те же таблицы
    assert not re.search("[А-Яа-яЁё]", EN.replace("ТОКЕН", "")), "в английской справке остался русский текст"


def test_user_guide_describes_every_category():
    for meta in CATEGORIES.values():
        assert meta["title"] in RU, f"в справке нет категории «{meta['title']}»"
    table = RU.split("### Категории")[1].split("###")[0]
    assert len([line for line in table.splitlines() if line.startswith("| ") and "---" not in line]) - 1 == len(CATEGORIES)


def test_changelog_is_maintained():
    log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Не выпущено]" in log
    released = re.findall(r"^## \[(\d+\.\d+\.\d+)\] — \d{4}-\d{2}-\d{2}$", log, re.M)
    assert released and released == sorted(released, key=lambda v: tuple(map(int, v.split("."))), reverse=True)
    # версия в коде не отстаёт от последней выпущенной записи
    assert tuple(map(int, __version__.split(".")[:3])) >= tuple(map(int, released[0].split(".")))


def test_every_adr_is_indexed_and_complete():
    adr = ROOT / "docs/adr"
    index = (adr / "README.md").read_text(encoding="utf-8")
    files = sorted(p for p in adr.glob("[0-9][0-9][0-9][0-9]-*.md") if not p.name.startswith("0000"))
    assert len(files) >= 13
    numbers = [int(p.name[:4]) for p in files]
    assert numbers == list(range(1, len(files) + 1)), "номера ADR идут подряд без пропусков"
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert p.name in index, f"{p.name} нет в docs/adr/README.md"
        for section in ("**Статус:**", "## Контекст", "## Решение", "## Альтернативы", "## Последствия"):
            assert section in text, f"{p.name}: нет раздела {section}"


def test_help_page_is_served(client):
    assert client.get("/help").status_code == 200
    for lang in ("ru", "en"):
        r = client.get(f"/static/help/guide.{lang}.md")
        assert r.status_code == 200 and r.text.startswith("# ")
    assert client.get("/healthz").json()["version"] == __version__
