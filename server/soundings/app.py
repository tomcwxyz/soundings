import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from soundings.adapters.charity_commission import CharityCommissionAdapter
from soundings.adapters.companies_house import CompaniesHouseAdapter
from soundings.adapters.dfe_explore.adapter import DfeExploreAdapter
from soundings.adapters.dwp_statxplore.adapter import DwpStatXploreAdapter
from soundings.adapters.find_that_charity import FindThatCharityAdapter
from soundings.adapters.foe_green_space import FoeGreenSpaceAdapter
from soundings.adapters.givefood.adapter import GiveFoodAdapter
from soundings.adapters.gov_wales_wimd2025.loader import Wimd2025Loader
from soundings.adapters.mhclg_homelessness import HomelessnessAdapter
from soundings.adapters.mhclg_imd2025.adapter import MhclgImd2019Adapter, MhclgImd2025Adapter
from soundings.adapters.ohid_fingertips import FingertipsAdapter
from soundings.adapters.ons_affordability import OnsAffordabilityAdapter
from soundings.adapters.ons_aps.adapter import OnsApsAdapter
from soundings.adapters.ons_census2021.adapter import OnsCensus2021Adapter
from soundings.adapters.ons_crime import OnsCrimeAdapter
from soundings.adapters.ons_mid_year_estimates.adapter import OnsMidYearEstimatesAdapter
from soundings.adapters.openaq.adapter import OpenAqAdapter
from soundings.adapters.openweather.adapter import OpenWeatherAdapter
from soundings.adapters.oscr.loader import OscrLoader
from soundings.adapters.osm_overpass.adapter import OsmOverpassAdapter
from soundings.adapters.postcodes_io.adapter import PostcodesIoAdapter
from soundings.adapters.ppfi import PpfiAdapter
from soundings.adapters.sport_england import SportEnglandActiveLivesAdapter
from soundings.adapters.threesixtygiving import ThreeSixtyGivingAdapter
from soundings.alerts import send_alert
from soundings.ask.conversation_store import ConversationStore
from soundings.ask.limits import AskLimits
from soundings.cache.answer_cache import AnswerCacheStore
from soundings.capture.middleware import CaptureMiddleware
from soundings.capture.rate_limit import FullConsentRateLimiter
from soundings.capture.raw_writer import RawRecordWriter
from soundings.capture.replay import replay_pending
from soundings.capture.sanitisation.build import build_default_pipeline
from soundings.capture.sanitisation.config import load_sanitisation_config
from soundings.capture.sanitiser_worker import SanitiserWorker
from soundings.catalogue.loader import load_catalogue_into_db
from soundings.contribute.access import AccessService
from soundings.contribute.auth import build_magic_links
from soundings.core.config import get_settings
from soundings.db.engine import get_engine
from soundings.geography.service import GeographyService
from soundings.http.ask import router as ask_router
from soundings.http.capture import router as capture_router
from soundings.http.catalogue import router as catalogue_router
from soundings.http.contribute import router as contribute_router
from soundings.http.errors import install_error_envelope
from soundings.http.health import router as health_router
from soundings.http.observations import router as observations_router
from soundings.http.place_geometry import router as place_geometry_router
from soundings.http.question_bank import legacy_router as legacy_corpus_router
from soundings.http.question_bank import router as question_bank_router
from soundings.http.session import SessionMiddleware
from soundings.http.sources import router as sources_router
from soundings.http.tools import router as tools_router
from soundings.mcp.server import build_mcp_server
from soundings.mcp.sharing import SharingFromAddress
from soundings.orchestration.orchestrator import IndicatorOrchestrator
from soundings.orchestration.registry import AdapterRegistry
from soundings.seed.themes import seed_themes

CATALOGUE_DIR = Path(__file__).resolve().parent.parent.parent / "catalogue"
POSTCODES_IO_TTL = timedelta(hours=720)


def configure_ask_logging(level: str) -> None:
    # Uvicorn configures its own loggers, leaving application INFO logs muted.
    # Limit this change to Ask measurements; other namespaces may log secrets.
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("soundings.ask").setLevel(level.upper())


def build_adapter_registry(engine: object) -> AdapterRegistry:
    """Shared registry construction for the FastAPI lifespan and the
    standalone `pre_warmer` daemon. Both processes need the same adapter
    set; this keeps them in lock-step.
    """
    registry = AdapterRegistry(engine)  # type: ignore[arg-type]
    registry.register("ons.mid_year_estimates", OnsMidYearEstimatesAdapter)
    registry.register("ons.census2021", OnsCensus2021Adapter)
    registry.register("mhclg.imd2025", MhclgImd2025Adapter)
    registry.register("gov_wales.wimd2025", Wimd2025Loader)
    registry.register("mhclg.imd2019", MhclgImd2019Adapter)
    registry.register("ohid.fingertips", FingertipsAdapter)
    registry.register("dwp.statxplore", DwpStatXploreAdapter)
    registry.register("dfe.explore", DfeExploreAdapter)
    registry.register("ons.aps", OnsApsAdapter)
    registry.register("ons.crime", OnsCrimeAdapter)
    registry.register("ons.affordability", OnsAffordabilityAdapter)
    registry.register("mhclg.live_tables", HomelessnessAdapter)
    registry.register("openaq", OpenAqAdapter)
    registry.register("openweather", OpenWeatherAdapter)
    registry.register("osm_overpass", OsmOverpassAdapter)
    registry.register("givefood", GiveFoodAdapter)
    registry.register("charity_commission", CharityCommissionAdapter)
    registry.register("oscr", OscrLoader)
    registry.register("companies_house", CompaniesHouseAdapter)
    registry.register("foe.green_space", FoeGreenSpaceAdapter)
    registry.register("hasp.ppfi", PpfiAdapter)
    registry.register("threesixtygiving", ThreeSixtyGivingAdapter)
    registry.register("find_that_charity", FindThatCharityAdapter)
    registry.register("sport_england", SportEnglandActiveLivesAdapter)
    return registry


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_ask_logging(get_settings().log_level)
    engine = get_engine()
    await load_catalogue_into_db(
        engine,
        sources_path=CATALOGUE_DIR / "sources.yaml",
        indicators_path=CATALOGUE_DIR / "indicators.yaml",
    )
    await seed_themes(engine)  # observations can't be submitted without them

    registry = build_adapter_registry(engine)

    postcodes_io = PostcodesIoAdapter(engine, ttl=POSTCODES_IO_TTL)

    sanitisation_config = load_sanitisation_config()

    app.state.engine = engine
    app.state.adapter_registry = registry
    app.state.orchestrator = IndicatorOrchestrator(engine, registry)
    app.state.geography_service = GeographyService(engine, postcodes_io)
    app.state.raw_writer = RawRecordWriter(engine)
    app.state.answer_cache = AnswerCacheStore(engine)
    app.state.conversation_store = ConversationStore()
    settings = get_settings()
    app.state.ask_limits = AskLimits(
        engine,
        per_hour=settings.ask_questions_per_hour,
        per_day=settings.ask_questions_per_day,
        daily_usd=settings.ask_daily_budget_usd,
        alert=send_alert,
    )
    app.state.rate_limiter = FullConsentRateLimiter(
        engine,
        threshold=sanitisation_config.asker_purpose.rate_limit.full_consent_per_session_per_hour,
    )
    app.state.magic_link_service = build_magic_links(engine, settings)
    app.state.contributor_access = AccessService(
        engine, app.state.magic_link_service, alert=send_alert
    )

    # Full six-rule pipeline assembled by build_default_pipeline. Loads
    # LSOA/MSOA names, small-organisation names and spaCy en_core_web_sm.
    # Names are read once, so newly loaded ones apply after a restart.
    pipeline = await build_default_pipeline(engine, sanitisation_config)
    app.state.sanitiser_worker = SanitiserWorker(
        engine, pipeline, sanitisation_config, alert=send_alert
    )
    app.state.background_tasks = set[asyncio.Task[None]]()

    # Catch any sanitiser rows left at 'pending' from a previous crash.
    # Run as a background task so startup isn't blocked on a backlog.
    replay_task = asyncio.create_task(replay_pending(engine, app.state.sanitiser_worker))
    app.state.background_tasks.add(replay_task)
    replay_task.add_done_callback(app.state.background_tasks.discard)

    # MCP server uses the same tool handlers + app.state.
    mcp_server = build_mcp_server(state=app.state)
    app.mount("/mcp", SharingFromAddress(mcp_server.sse_app()))

    yield


app = FastAPI(title="Soundings", version="0.0.1", lifespan=lifespan)
# Order matters: CaptureMiddleware wraps the inner stack and reads
# `request.state.session` set by SessionMiddleware, so SessionMiddleware
# must run first on the way in. add_middleware prepends, so the LAST
# add_middleware call runs FIRST on requests.
app.add_middleware(CaptureMiddleware)
app.add_middleware(SessionMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().ui_origin],
    # Cookies (session + consent + sector) must round-trip on UI ↔ API
    # calls. allow_origins stays locked to SOUNDINGS_UI_ORIGIN.
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
# Outermost, so it sees finished responses. Boundaries compress to about a third.
# Streams (text/event-stream) are left alone by Starlette.
app.add_middleware(GZipMiddleware, minimum_size=10_000, compresslevel=4)
app.include_router(health_router)
app.include_router(tools_router)
app.include_router(ask_router)
app.include_router(sources_router)
app.include_router(catalogue_router)
app.include_router(capture_router)
app.include_router(question_bank_router)
app.include_router(legacy_corpus_router)
app.include_router(place_geometry_router)
app.include_router(contribute_router)
app.include_router(observations_router)
install_error_envelope(app)
