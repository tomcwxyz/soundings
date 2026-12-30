import httpx
import pytest

from soundings.adapters.nomis.client import NomisClient


async def test_nomis_client_builds_correct_url() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(
            200,
            json={
                "obs": [
                    {
                        "obs_value": {"value": 100},
                        "geography": {"geogcode": "E01000001"},
                        "time": {"description": "2021"},
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http:
        client = NomisClient(http_client=http)
        result = await client.get_observations(
            dataset_id="NM_2010_1",
            geography="E01000001",
            measures="20100",
            time="latest",
        )
    assert "/dataset/NM_2010_1.data.json" in captured["url"]
    assert "geography=E01000001" in captured["url"]
    assert result["obs"][0]["obs_value"]["value"] == 100


async def test_nomis_client_attaches_api_key_when_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOMIS_API_KEY", "secret-key")
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["uid_param"] = request.url.params.get("uid", "")
        return httpx.Response(200, json={"obs": []})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http:
        client = NomisClient(http_client=http)
        await client.get_observations(dataset_id="NM_2010_1", geography="E01000001")
    assert captured["uid_param"] == "secret-key"


def _serving(known: list[str], asked: list[list[str]], at_most: int) -> httpx.MockTransport:
    """Nomis, which leaves out unknown places and any beyond its size limit."""

    def handler(request: httpx.Request) -> httpx.Response:
        codes = request.url.params["geography"].split(",")
        asked.append(codes)
        found = [c for c in codes if c in known][:at_most]
        if not found:
            return httpx.Response(200, json={"error": "Query returned no data"})
        return httpx.Response(200, json={"obs": [{"geography": {"geogcode": c}} for c in found]})

    return httpx.MockTransport(handler)


async def _codes_returned(transport: httpx.MockTransport, codes: list[str]) -> list[str]:
    async with httpx.AsyncClient(transport=transport) as http:
        client = NomisClient(http_client=http, rate_per_second=1000)
        return [
            o["geography"]["geogcode"]
            async for batch in client.observations_by_batch(codes, dataset_id="NM_2010_1")
            for o in batch
        ]


async def test_many_places_are_fetched_together() -> None:
    codes = [f"E{i:08}" for i in range(250)]
    asked: list[list[str]] = []
    assert await _codes_returned(_serving(codes, asked, at_most=1000), codes) == codes
    assert [len(a) for a in asked] == [100, 100, 50]


async def test_places_cut_off_by_the_size_limit_are_asked_for_again() -> None:
    codes = [f"E{i:08}" for i in range(100)]
    asked: list[list[str]] = []
    assert await _codes_returned(_serving(codes, asked, at_most=40), codes) == codes
    assert [len(a) for a in asked] == [100, 60, 20]


async def test_unknown_places_are_given_up_on() -> None:
    asked: list[list[str]] = []
    transport = _serving(["E1", "E3"], asked, at_most=1000)
    assert await _codes_returned(transport, ["E1", "E2", "E3"]) == ["E1", "E3"]
    assert asked == [["E1", "E2", "E3"], ["E2"]]
