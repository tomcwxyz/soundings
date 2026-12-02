"""Optional framework indicators must not enter default place profiles."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from soundings.tools.get_place_profile import _resolve_indicators


async def test_default_profiles_exclude_optional_external_namespace() -> None:
    engine = MagicMock()
    conn = engine.connect.return_value.__aenter__.return_value
    conn.execute = AsyncMock()
    conn.execute.return_value.all.return_value = [SimpleNamespace(key="population.total")]
    result = await _resolve_indicators(engine, [])
    assert result == ["population.total"]
    query = str(conn.execute.await_args.args[0])
    assert "NOT LIKE 'external.%'" in query


async def test_explicit_external_indicator_remains_selectable() -> None:
    engine = MagicMock()
    conn = engine.connect.return_value.__aenter__.return_value
    conn.execute = AsyncMock()
    key = "external.gpi.overall_rank"
    conn.execute.return_value.all.return_value = [SimpleNamespace(key=key)]
    result = await _resolve_indicators(engine, [key])
    assert result == [key]
    assert conn.execute.await_args.args[1]["exact"] == [key]
