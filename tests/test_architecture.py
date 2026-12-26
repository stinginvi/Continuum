"""M1 与 M2 的模块边界与手动来源隔离。这里不模拟真实客户端的接入能力。"""
import ast
from pathlib import Path

import pytest

from continuum_m1.archive import Scope
from continuum_m1.parser import parse


PACKAGE = Path(__file__).resolve().parents[1] / "continuum_m1"


def dependencies(module):
    tree = ast.parse((PACKAGE / f"{module}.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            prefix = (node.module or "").removeprefix("continuum_m1.")
            names = [prefix] if prefix and prefix != "continuum_m1" else [
                alias.name for alias in node.names
            ]
        else:
            continue
        for name in names:
            yield name.removeprefix("continuum_m1.").split(".")[0]


@pytest.mark.parametrize("module", ["archive", "importer", "parser", "storage", "schema", "service", "repository", "domain", "retrieval", "erasure"])
def test_non_ui_modules_do_not_import_desktop(module):
    assert not set(dependencies(module)) & {
        "PySide6", "PyQt6", "widgets", "dialogs", "window", "main"
    }


@pytest.mark.parametrize("module", ["window", "dialogs", "widgets", "workbench"])
def test_screens_do_not_open_storage_or_use_platform_crypto(module):
    # widgets 目前捕获 sqlite3.IntegrityError，后续由应用层转换为业务错误。
    assert not set(dependencies(module)) & {"storage", "schema", "win32crypt"}
    tree = ast.parse((PACKAGE / f"{module}.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            assert node.attr not in {"db", "executescript", "executemany", "CryptUnprotectData"}
            if isinstance(node.value, ast.Name) and node.value.id == "sqlite3":
                assert node.attr in {"IntegrityError", "Error"}


def test_same_message_number_different_manual_sources(store, pid):
    category = next(iter(store.labels(pid, "category")))
    recipient = store.add(pid, "recipient", "接收方")
    entries = parse("## M07 用户\n保持本地存储")

    def save(platform, session="", messages=entries):
        plan = store.preview(pid, session, platform, "相同标题", messages, category)
        return store.commit(plan)

    first = save("Codex")
    second = save("Claude")
    assert first != second
    original = next(store.messages(pid, first))
    other = next(store.messages(pid, second))
    assert original["ref"] == other["ref"] == "M07"
    assert original["id"] != other["id"]
    grant = Scope({first}, {category}, True, True)
    store.authorize(pid, recipient, "copy", grant, store.version(pid))
    permitted = store.spans(pid, original["id"])[0]["id"]
    assert store.eligible(pid, recipient, "copy") == [permitted]
    assert not store.eligible(pid, recipient, "auto")

    save("Claude", second, parse("## M07 用户\n另一来源独立修订"))
    assert next(store.messages(pid, second))["rev"] == 2
    assert next(store.messages(pid, first)) == original
    assert store.eligible(pid, recipient, "copy") == [permitted]


@pytest.mark.parametrize("module", ["domain", "policy", "retrieval", "service"])
def test_memory_rules_are_platform_independent(module):
    assert not set(dependencies(module)) & {
        "PySide6", "win32crypt", "win32clipboard", "sqlite3", "storage", "schema",
        "repository", "window", "dialogs", "widgets", "workbench", "archive", "outputs",
    }
    text = (PACKAGE / f"{module}.py").read_text(encoding="utf-8")
    assert not any(platform in text for platform in ("Codex", "ChatGPT", "Claude"))
