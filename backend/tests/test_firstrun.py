import asyncio
import shutil
from pathlib import Path

import pytest
import tasks
from backend.app import main
from backend.app.api import routes
from backend.app.config import Settings
from backend.app.datadir import DataDirError, resolve_storage

REAL_SEED = Path(__file__).resolve().parents[2] / "seed"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("DATA_DIR", "IMPORTS_DIR", "START_EMPTY"):
        monkeypatch.delenv(name, raising=False)


def settings(**kwargs) -> Settings:
    return Settings(_env_file=None, embeddings="mock", llm_provider="mock", **kwargs)


def test_family_default_is_git_ignored_folder_with_imports_inside(tmp_path):
    root = tmp_path.resolve()
    storage = resolve_storage(settings(start_empty=True), root)
    assert storage.data_dir == root / "relate-data-family"
    assert storage.demo is False
    assert storage.imports_dir == root / "relate-data-family" / "imports"
    assert not (root / "relate-data-family").exists()


def test_demo_default_and_relative_explicit_folder(tmp_path):
    root = tmp_path.resolve()
    storage = resolve_storage(settings(), root)
    assert storage.data_dir == root / "relate-data"
    assert storage.demo is True
    assert storage.imports_dir == root / "imports"
    explicit = resolve_storage(settings(data_dir=Path("priya-home")), root)
    assert explicit.data_dir == root / "priya-home"
    assert explicit.demo is False
    assert explicit.imports_dir == root / "priya-home" / "imports"


@pytest.mark.parametrize("given", [Path("relate-data"), None])
def test_start_empty_is_refused_for_the_committed_demo_folder(tmp_path, given):
    root = tmp_path.resolve()
    data_dir = given if given is not None else root / "relate-data"
    with pytest.raises(DataDirError) as err:
        resolve_storage(settings(start_empty=True, data_dir=data_dir), root)
    text = str(err.value)
    assert "START_EMPTY" in text and "DATA_DIR" in text
    assert str(root / "relate-data") in text


def test_start_empty_with_other_folder_and_demo_folder_without_it(tmp_path):
    root = tmp_path.resolve()
    other = resolve_storage(settings(start_empty=True, data_dir=root / "mira"), root)
    assert other.data_dir == root / "mira" and other.demo is False
    demo = resolve_storage(settings(start_empty=False, data_dir=Path("relate-data")), root)
    assert demo.demo is True and demo.data_dir == root / "relate-data"


def test_explicit_means_set_from_the_environment(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setenv("DATA_DIR", "relate-data")
    monkeypatch.setenv("START_EMPTY", "true")
    with pytest.raises(DataDirError):
        resolve_storage(Settings(_env_file=None, embeddings="mock"), root)
    monkeypatch.setenv("DATA_DIR", "dev-home")
    storage = resolve_storage(Settings(_env_file=None, embeddings="mock"), root)
    assert storage.data_dir == root / "dev-home"


def test_explicit_means_set_from_an_env_file(tmp_path):
    root = tmp_path.resolve()
    env = tmp_path / "family.env"
    env.write_text("DATA_DIR=relate-data\nSTART_EMPTY=true\n", encoding="utf-8")
    with pytest.raises(DataDirError):
        resolve_storage(Settings(_env_file=env, embeddings="mock"), root)


def test_explicit_imports_dir_wins_in_both_cases(tmp_path):
    root = tmp_path.resolve()
    demo = resolve_storage(settings(imports_dir=root / "uploads"), root)
    assert demo.demo and demo.imports_dir == root / "uploads"
    family = resolve_storage(settings(start_empty=True, imports_dir=Path("uploads")), root)
    assert not family.demo and family.imports_dir == root / "uploads"


def test_family_folder_is_kept_when_start_empty_flips_to_false(tmp_path):
    root = tmp_path.resolve()
    before = resolve_storage(settings(), root)
    assert before.demo and before.data_dir == root / "relate-data"
    (root / "relate-data-family" / "household").mkdir(parents=True)
    after = resolve_storage(settings(start_empty=False), root)
    assert after.data_dir == root / "relate-data-family"
    assert after.demo is False
    assert after.imports_dir == root / "relate-data-family" / "imports"
    explicit = resolve_storage(settings(data_dir=root / "mira"), root)
    assert explicit.data_dir == root / "mira"


@pytest.mark.parametrize("start_empty", [True, False])
def test_blank_data_dir_is_refused_because_it_is_the_project_root(
    tmp_path, monkeypatch, start_empty
):
    root = tmp_path.resolve()
    monkeypatch.setenv("DATA_DIR", "")
    with pytest.raises(DataDirError) as err:
        resolve_storage(Settings(_env_file=None, embeddings="mock", start_empty=start_empty), root)
    text = str(err.value)
    assert "DATA_DIR" in text and str(root) in text


def test_blank_imports_dir_is_refused_because_it_is_the_project_root(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setenv("IMPORTS_DIR", "")
    with pytest.raises(DataDirError) as err:
        resolve_storage(Settings(_env_file=None, embeddings="mock"), root)
    text = str(err.value)
    assert "IMPORTS_DIR" in text and str(root) in text


@pytest.mark.parametrize("start_empty", [True, False])
def test_folder_inside_the_committed_demo_folder_is_refused(tmp_path, start_empty):
    root = tmp_path.resolve()
    with pytest.raises(DataDirError) as err:
        resolve_storage(
            settings(start_empty=start_empty, data_dir=Path("relate-data") / "family"), root
        )
    text = str(err.value)
    assert "DATA_DIR" in text and str(root / "relate-data" / "family") in text
    sibling = resolve_storage(settings(data_dir=Path("relate-data-priya")), root)
    assert sibling.data_dir == root / "relate-data-priya"


def test_folder_nested_deeper_inside_the_demo_folder_is_refused(tmp_path):
    root = tmp_path.resolve()
    with pytest.raises(DataDirError) as err:
        resolve_storage(settings(data_dir=Path("relate-data") / "a" / "b"), root)
    assert str(root / "relate-data" / "a" / "b") in str(err.value)


def test_family_folder_without_a_household_does_not_replace_the_demo(tmp_path):
    root = tmp_path.resolve()
    (root / "relate-data-family" / "imports").mkdir(parents=True)
    storage = resolve_storage(settings(start_empty=False), root)
    assert storage.demo is True
    assert storage.data_dir == root / "relate-data"


def test_lifespan_refuses_the_demo_folder_for_a_real_family(tmp_path, monkeypatch):
    root = tmp_path.resolve()

    async def scenario():
        monkeypatch.setattr(main, "ROOT", root)
        shutil.copytree(REAL_SEED, root / "seed")
        app = main.create_app(settings(start_empty=True, data_dir=root / "relate-data"))
        with pytest.raises(DataDirError):
            await app.router.lifespan_context(app).__aenter__()
        assert not (root / "relate-data" / "household").exists()

    asyncio.run(scenario())


def test_lifespan_family_default_starts_empty_in_the_ignored_folder(tmp_path, monkeypatch, capsys):
    root = tmp_path.resolve()

    async def scenario():
        monkeypatch.setattr(main, "ROOT", root)
        shutil.copytree(REAL_SEED, root / "seed")
        app = main.create_app(settings(start_empty=True))
        async with app.router.lifespan_context(app):
            family = root / "relate-data-family"
            assert (family / "household").exists()
            assert app.state.wegotchu.sources.imports_dir == family / "imports"
            assert (await app.state.wegotchu.onboarding.status())["state"] == "empty"
        assert not (root / "relate-data").exists()
        return family

    family = asyncio.run(scenario())
    assert f"wegotchu data folder: {family}" in capsys.readouterr().out


def test_lifespan_demo_default_builds_seed_and_prints_no_data_folder(tmp_path, monkeypatch, capsys):
    root = tmp_path.resolve()

    async def scenario():
        monkeypatch.setattr(main, "ROOT", root)
        shutil.copytree(REAL_SEED, root / "seed")
        app = main.create_app(settings())
        async with app.router.lifespan_context(app):
            assert (root / "relate-data" / "household").exists()
            assert app.state.wegotchu.sources.imports_dir == root / "imports"
        assert not (root / "relate-data-family").exists()

    asyncio.run(scenario())
    assert "wegotchu data folder" not in capsys.readouterr().out


def test_tasks_default_data_dir_follows_the_same_rules():
    assert tasks.default_data_dir(settings(data_dir=Path("priya-home"))) == (
        tasks.ROOT / "priya-home"
    )
    assert tasks.default_data_dir(settings(start_empty=True)) == (tasks.ROOT / "relate-data-family")
    with pytest.raises(DataDirError):
        tasks.default_data_dir(settings(start_empty=True, data_dir=Path("relate-data")))


def test_dead_demo_day_constant_is_gone():
    assert not hasattr(routes, "DEMO_DAY")
