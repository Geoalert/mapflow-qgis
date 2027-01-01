"""Pure-Python tests: API parsing, the run draft (payload, estimate, issues) and scenario matching."""
import re

import pytest
from pathlib import Path

from mapflow_next.core.draft import MIN_ORDER, AreaOfInterest, ImageryChoice, RunDraft
from mapflow_next.core.messages import describe
from mapflow_next.core.models import (BillingType, DataProvider, Model, PlannedProcessing, Processing, Project, Role,
                                      Status, UserStatus, planned_processings)
from mapflow_next.core.scenarios import Catalogue, match_model, resolve, scenario_for_model
from mapflow_next.config import RESOURCES, Config, Links, load_config
from mapflow_next.core import oauth

from .fixtures import (ARCGIS, BUILDINGS, ESRI_WAYBACK, FOREST, MULTI, ROADS, OPEN_DATA, MAPBOX, PROJECT, STATUS,
                       planned_json, processing_json)


def test_model_prices_and_options():
    model = Model.from_api(BUILDINGS)
    assert model.base_price == 10
    assert [b.name for b in model.options] == ["classification", "heights", "simplification"]
    assert model.price({"heights"}) == 20
    assert model.blocks_payload({"classification"}) == [
        {"name": "classification", "enabled": True}, {"name": "heights", "enabled": False},
        {"name": "simplification", "enabled": False}]
    assert model.short_name == "Buildings"


def test_storage_limits_from_the_memory_answer():
    """spec/002_C § Storage Endpoints: the two limits replace the built-in ones; free space counts only when
    Mapflow limits the account's storage."""
    from mapflow_next.core.models import StorageLimits
    full = StorageLimits.from_api({"memoryLimit": 10_000, "memoryUsed": 400, "memoryFree": 9_600,
                                   "maxUploadFileSize": 5_000, "maxPixelCount": 100_000})
    assert (full.max_upload_bytes, full.max_side_pixels, full.free_bytes) == (5_000, 100_000, 9_600)
    assert (full.storage_used_bytes, full.storage_limit_bytes) == (400, 10_000)
    # null (spec/002_E: limiting off), missing, zero, text and a bool are "no value"
    for answer in ({}, None, [], "x", {"maxUploadFileSize": None, "maxPixelCount": None},
                   {"maxUploadFileSize": 0, "maxPixelCount": 0}, {"maxUploadFileSize": "big", "maxPixelCount": True}):
        empty = StorageLimits.from_api(answer)
        assert (empty.max_upload_bytes, empty.max_side_pixels, empty.free_bytes) == (None, None, None), answer
    assert StorageLimits.from_api({"maxUploadFileSize": "5000"}).max_upload_bytes is None     # a text is no number
    assert StorageLimits.from_api({"maxPixelCount": 7.0}).max_side_pixels == 7
    # free space is unknown when the storage is not limited, even if a number comes with it
    for limit in (None, 0):
        assert StorageLimits.from_api({"memoryLimit": limit, "memoryFree": 500}).free_bytes is None
    assert StorageLimits.from_api({"memoryLimit": 100, "memoryFree": None}).free_bytes is None
    assert StorageLimits.from_api({"memoryLimit": 100, "memoryFree": 0}).free_bytes == 0
    over_quota = StorageLimits.from_api({"memoryLimit": 100, "memoryFree": -5})
    assert (over_quota.free_bytes, over_quota.storage_used_bytes) == (-5, 105)


def test_a_size_limit_prints_without_a_trailing_zero():
    from mapflow_next.core.formatting import size_limit
    assert size_limit(2 * 1024 ** 3) == "2 GB"
    assert size_limit(10 * 1024 ** 3) == "10 GB"
    assert size_limit(int(2.5 * 1024 ** 3)) == "2.5 GB"
    assert size_limit(100) == "100 B"
    assert size_limit(5 * 1024) == "5 KB"


def test_model_price_comes_from_price_per_sq_km():
    # As GET /projects/{id} lists 🏠 Buildings: the price in pricePerSqKm, the required blocks at 0
    real = {"id": "48d77088", "name": "🏠 Buildings", "pricePerSqKm": 10,
            "blocks": [{"name": "Buildings", "optional": False, "price": 0},
                       {"name": "Segmentation", "optional": False, "price": 0},
                       {"name": "Heights", "optional": True, "price": 10}]}
    model = Model.from_api(real)
    assert model.base_price == 10 and model.price({"Heights"}) == 20
    # No pricePerSqKm: the required blocks' prices are the model's
    assert Model.from_api({"id": "x", "name": "x", "blocks": [{"name": "a", "optional": False, "price": 4}]}
                          ).base_price == 4


def test_prices_per_km2_are_rounded():
    from mapflow_next.core.formatting import per_km2, rate
    # Real imagery prices (Mapbox z17–z21, Global mosaic 2021 z17–z18)
    assert [rate(p) for p in (0.5327332298643699, 2.1309329194574795, 8.523731677829918, 34.09492671131967,
                              136.3797068452787, 9.999999999991775, 39.9999999999671)] == \
        ["0.53", "2.1", "8.5", "34", "136", "10", "40"]
    assert rate(10) == "10" and rate(0) == "0" and rate(0.004) == "<0.01" and rate(2559.99) == "2,560"
    assert per_km2(5) == "5 cr/km²"


def test_my_data_address_follows_the_environment():
    assert Config(env="production", server="s").my_data_url == "https://app.mapflow.ai/my-data"
    assert Config(env="staging", server="s", web="https://web.example/").my_data_url == "https://web.example/my-data"


def test_processing_aois_are_a_list():
    from mapflow_next.core.models import aois_geojson
    square = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    # What Mapflow answers: a list. "Run again" failed on it with AttributeError: 'list' object has no 'get'
    real = aois_geojson([{"id": "a1", "status": "OK", "percentCompleted": 100, "geometry": square},
                         {"id": "a2", "geometry": None}])
    assert real == {"type": "FeatureCollection",
                    "features": [{"type": "Feature", "geometry": square, "properties": {"id": "a1"}}]}
    assert len(aois_geojson({"aois": [{"id": "a1", "geometry": square}]})["features"]) == 1
    assert aois_geojson(None)["features"] == [] and aois_geojson([])["features"] == []


def test_status_and_providers():
    status = UserStatus.from_api(STATUS)
    assert status.billing is BillingType.credits
    assert status.remaining_credits == 1240
    mapbox = status.data_providers[0]
    assert mapbox.zooms == [17, 18, 19]
    assert mapbox.nearest_zoom(20) == 19 and mapbox.nearest_zoom(None) == 19
    assert mapbox.price_at(18) == 3


def test_esri_wayback_is_not_a_basemap():
    """spec/002_G § The provider row: Mapflow lists Esri Wayback with the basemaps and refuses it as `dataProvider`,
    so the run form never offers it as one, whatever its place in the list and the case of its name."""
    assert [p.name for p in UserStatus.from_api(STATUS).data_providers] == ["mapbox", "arcgis"]
    first = dict(STATUS, dataProviders=[dict(ESRI_WAYBACK, name="ESRI_Wayback"), ARCGIS])
    assert [p.name for p in UserStatus.from_api(first).data_providers] == ["arcgis"]


def test_project_roles():
    own = Project.from_api(PROJECT, "me@example.com")
    assert own.role is Role.owner and own.aoi_area_limit_km2 == 100
    shared = dict(PROJECT, shareProject={"owners": [{"email": "boss@example.com"}],
                                         "users": [{"email": "ME@example.com", "role": "contributor"}]})
    assert Project.from_api(shared, "me@example.com ").role is Role.contributor
    assert Project.from_api(shared, "stranger@example.com").role is Role.readonly
    assert not Project.from_api(shared, "").role.can_run


def test_rename_is_for_the_owner_and_never_for_the_default_project():
    """spec/002_A § Plugin behaviour: rename and delete are offered to the project's owner, never for the default
    project."""
    me = "me@example.com"
    own = Project.from_api(dict(PROJECT, isDefault=False, shareProject=None), me)
    assert own.role is Role.owner and own.can_edit
    listed = dict(PROJECT, isDefault=False, shareProject={"owners": [{"email": "ME@example.com"}], "users": []})
    assert Project.from_api(listed, me).can_edit
    for role in ("contributor", "maintainer", "readonly"):
        shared = dict(PROJECT, isDefault=False, shareProject={"owners": [{"email": "boss@example.com"}],
                                                              "users": [{"email": me, "role": role}]})
        assert not Project.from_api(shared, me).can_edit, role
    stranger = dict(PROJECT, isDefault=False, shareProject={"owners": [], "users": [{"email": "a@b.c"}]})
    assert not Project.from_api(stranger, me).can_edit
    default = Project.from_api(dict(PROJECT, isDefault=True), me)
    assert default.role is Role.owner and default.is_default and not default.can_edit


def test_restart_is_for_failed_and_cancelled_and_for_roles_that_may_run():
    """spec/002_B § Plugin behaviour: Restart is offered for a failed or a cancelled processing, to every role
    that may run one."""
    offered = {status for status in Status if status.can_restart}
    assert offered == {Status.failed, Status.cancelled}
    assert not any(s.can_restart for s in (Status.ok, Status.in_progress, Status.awaiting, Status.refunded,
                                           Status.unprocessed))
    assert [role for role in Role if role.can_run] == [Role.contributor, Role.maintainer, Role.owner]
    # A role that may run but not manage: Restart does not depend on can_manage
    assert Role.contributor.can_run and not Role.contributor.can_manage
    assert not Role.readonly.can_run and not Role.readonly.can_manage


def test_processing_parsing():
    processing = Processing.from_api(processing_json("p1", "OK", 100))
    assert processing.status is Status.ok and processing.is_done and processing.is_final
    assert processing.source.kind == "provider" and processing.source.zoom == 18
    assert processing.area_km2 == pytest.approx(2.4)
    assert processing.enabled_blocks == ["classification"]
    running = Processing.from_api(processing_json("p2", "IN_PROGRESS", 40))
    assert running.is_running and not running.is_final


def _draft(area=2.4, zoom=19):
    model = Model.from_api(BUILDINGS)
    provider = DataProvider.from_api(MAPBOX)
    aoi = AreaOfInterest("Old town", {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 1], [0, 0]]]},
                         area_km2=area, max_bbox_km2=area * 1.3, polygons=1, layer_id="L1")
    return RunDraft(model=model, options={"heights"}, aoi=aoi, imagery=ImageryChoice.from_provider(provider, zoom))


def test_payload_matches_the_v2_contract():
    payload = _draft().payload("project-1")
    assert payload["projectId"] == "project-1" and payload["wdId"] == "wd-buildings"
    assert payload["name"] == "Buildings · Old town"
    assert payload["params"] == {"sourceParams": {"dataProvider": {"providerName": "mapbox", "zoom": "19"}}}
    assert {"name": "heights", "enabled": True} in payload["blocks"]
    assert payload["geometry"]["type"] == "Polygon"


def test_other_imagery_payloads():
    mosaic = ImageryChoice.from_mosaic("m-1", "Drone")
    assert mosaic.source_params() == {"myImagery": {"mosaicId": "m-1"}}
    assert mosaic.price_per_km2 == 0
    image = ImageryChoice.from_catalog("img-9", "Maxar", 18, "Maxar scene")
    assert image.source_params() == {"imagerySearch": {"dataProvider": "maxar", "imageIds": ["img-9"], "zoom": 18}}
    assert image.price_per_km2 is None


def test_estimate_rounds_like_mapflow():
    estimate = _draft(area=2.4, zoom=19).estimate()
    assert estimate.per_km2 == 10 + 10 + 9
    assert estimate.credits == 70                       # ceil(2.4 * 29 = 69.6)
    small = _draft(area=0.2, zoom=18).estimate()
    assert small.billed_km2 == 1 and small.credits == 23   # areas under 1 km² are billed as 1 km²


def test_issues_point_at_the_right_step():
    project = Project.from_api(PROJECT, "me@example.com")
    status = UserStatus.from_api(STATUS)
    assert _draft().issues(project, status) == []
    empty = RunDraft()
    assert {i.field for i in empty.issues(project, status)} == {"model", "area", "imagery"}
    too_big = _draft(area=150)
    assert too_big.issues(project, status)[0].field == "area"
    poor = UserStatus.from_api(dict(STATUS, remainingCredits=10))
    assert _draft().issues(project, poor)[0].field == "account"
    # the server's figure wins over the local estimate
    assert _draft().issues(project, status, server_cost=2000)[0].field == "account"


def test_issues_carry_ways_out():
    project = Project.from_api(PROJECT, "me@example.com")
    poor = UserStatus.from_api(dict(STATUS, remainingCredits=10))
    assert _draft().issues(project, poor)[0].links == (("Top up", "top_up"),)
    # a catalog provider the plan doesn't include: Premium or support
    status = UserStatus.from_api(STATUS)          # searchDataProviders: maxar
    image = ImageryChoice.from_catalog("img-9", "orbview", 18, "Orbview scene")
    draft = _draft()
    draft.imagery = image
    blocked = [i for i in draft.issues(project, status) if i.field == "account"]
    assert blocked and dict(blocked[0].links).keys() == {"See plans", "Contact support"}
    assert status.can_search("maxar") and status.can_search("MAXAR") and not status.can_search("orbview")
    # the provider's smallest order
    big = UserStatus.from_api(dict(STATUS, searchDataProviders=[{"name": "orbview", "minAreaSqKm": 25}]))
    small = [i for i in draft.issues(project, big) if i.code == MIN_ORDER]
    assert small and "25.00 km²" in small[0].text
    draft.aoi.area_km2 = 30
    assert not [i for i in draft.issues(project, big) if i.code == MIN_ORDER]


@pytest.mark.parametrize("plan, ordered_from, in_plan", [
    (["skywatch"], "skywatch", True),
    (["skywatch_spot"], "skywatch_spot", True),
    (["skywatch", "skywatch_spot"], "skywatch_spot", True),
    (["maxar"], "skywatch_spot", False),
])
def test_a_skywatch_image_is_ordered_from_a_provider_of_the_plan(plan, ordered_from, in_plan):
    status = UserStatus.from_api(dict(STATUS, searchDataProviders=[{"name": name} for name in plan]))
    draft = _draft()
    draft.imagery = ImageryChoice.from_catalog("img-9", "skywatch_spot", 18, "Skywatch Spot scene", status=status)
    assert draft.imagery.catalog_provider == ordered_from
    assert draft.imagery.source_params()["imagerySearch"]["dataProvider"] == ordered_from
    issues = draft.issues(Project.from_api(PROJECT, "me@example.com"), status)
    assert (not [i for i in issues if i.field == "account"]) == in_plan


def test_the_generic_skywatch_provider_brings_its_name_and_smallest_order():
    status = UserStatus.from_api(dict(STATUS, searchDataProviders=[{"name": "skywatch", "minAreaSqKm": 25}]))
    draft = _draft()
    draft.imagery = ImageryChoice.from_catalog("img-9", "skywatch_pleiades_neo", 18, "Scene", status=status)
    assert draft.min_order(status) == (25, "Skywatch")


def test_only_skywatch_satellites_fall_back_to_the_generic_provider():
    status = UserStatus.from_api(dict(STATUS, searchDataProviders=[{"name": "skywatch"}]))
    image = ImageryChoice.from_catalog("img-9", "orbview", 18, "Orbview scene", status=status)
    assert image.catalog_provider == "orbview"


def test_ratings_are_read_from_processings():
    rated = dict(processing_json("p", "OK", 100), rating={"rating": 4, "feedback": "ok"})
    assert Processing.from_api(rated).rating == 4
    assert Processing.from_api(dict(processing_json("p", "OK", 100), rating=5)).rating == 5
    assert Processing.from_api(processing_json("p", "OK", 100)).rating == 0


def test_error_messages():
    assert "km²" in describe("TOO_LARGE_PROCESSING", {"area": 5e6, "aoiAreaLimit": 3e6})
    assert describe("dataloader.NoDataTile").startswith("The data provider contains no data")
    assert describe("SOMETHING_NEW", {"x": 1}, "Bad thing") == "Bad thing (x: 1)"


@pytest.fixture(scope="module")
def catalogue():
    return Catalogue.load(RESOURCES / "scenarios")


def test_catalogue(catalogue):
    assert len(catalogue.scenarios) == 16
    assert all(catalogue.image_path(s).exists() for s in catalogue.scenarios if s.image)
    assert [s.id for s in catalogue.popular(4)] == ["buildings", "forest", "veg-height", "crowns"]
    assert [s.id for s in catalogue.search("solar")] == ["solar"]


def test_scenarios_find_their_models(catalogue):
    models = [Model.from_api(m) for m in (BUILDINGS, FOREST, ROADS, MULTI, OPEN_DATA)]
    expected = {"buildings": "🏠 Buildings", "classes": "🏠 Buildings", "roads": "🚗 Roads",
                "multi": "[multi] Buildings + Roads + Forest", "veg-height": "🌲 Forest and trees",
                "opendata": "Download Open Data"}
    for scenario_id, name in expected.items():
        assert resolve(catalogue.get(scenario_id), models).model.name == name, scenario_id
    heights = resolve(catalogue.get("heights"), models)
    assert heights.options == ["heights"] and heights.zoom == 19
    classes = resolve(catalogue.get("classes"), models)
    assert classes.options == ["classification"] and not classes.missing_options
    crowns = resolve(catalogue.get("crowns"), [Model.from_api(BUILDINGS)])
    assert crowns.model is None


def test_scenario_for_model(catalogue):
    forest = Model.from_api(FOREST)
    assert scenario_for_model(catalogue, forest, ["heights"]).id == "veg-height"
    assert scenario_for_model(catalogue, forest, []).id == "forest"
    assert match_model([forest], {"all": ["road"]}) is None


def test_sign_in_addresses():
    production = Config("production", "https://whitemaps-production.mapflow.ai/rest")
    assert production.authorize_url == "https://auth.mapflow.ai/auth/realms/mapflow/protocol/openid-connect/auth"
    assert production.redirect_uri == "http://127.0.0.1:7070/qgis"
    settings = {"mapflow_next/auth_url": "http://localhost:9/oidc/"}
    staging = load_config(type("S", (), {"value": lambda self, k, d=None: settings.get(k, d)})(),
                          {"mapflow_env": "staging"})
    assert staging.server == "https://whitemaps-staging.mapflow.ai/rest"
    assert staging.token_url == "http://localhost:9/oidc/token"


@pytest.mark.parametrize("env, base", [
    ("production", "https://auth.mapflow.ai/auth/realms/mapflow/protocol/openid-connect"),
    ("staging", "https://auth-staging.mapflow.ai/auth/realms/mapflow-staging/protocol/openid-connect"),
    ("internal", "https://auth-internal.mapflow.ai/auth/realms/mapflow-internal/protocol/openid-connect"),
    ("duty", "https://auth-duty.mapflow.ai/auth/realms/mapflow-duty/protocol/openid-connect"),
])
def test_sign_in_host_of_each_environment(env, base):
    config = Config(env, f"https://whitemaps-{env}.mapflow.ai/rest")
    assert config.authorize_url == f"{base}/auth"
    assert config.token_url == f"{base}/token"


@pytest.mark.parametrize("env", ["production", "staging", "internal", "duty"])
def test_sign_in_override_wins_in_every_environment(env):
    settings = {"mapflow_next/auth_url": "http://localhost:9/oidc/"}
    config = load_config(type("S", (), {"value": lambda self, k, d=None: settings.get(k, d)})(), {"mapflow_env": env})
    assert config.token_url == "http://localhost:9/oidc/token"
    assert config.authorize_url == "http://localhost:9/oidc/auth"


def test_terms_of_use_address():
    terms = Links.of().terms
    assert terms == "https://mapflow.ai/terms-of-use-en.pdf"
    assert terms.startswith("https://")


# ---------- the domain `mapflow.ru` (spec/002 § The `mapflow.ru` domain) ----------

ENVIRONMENTS = ["production", "staging", "internal", "duty"]
AUTH_PREFIX = {"production": ("auth", "mapflow"), "staging": ("auth-staging", "mapflow-staging"),
               "internal": ("auth-internal", "mapflow-internal"), "duty": ("auth-duty", "mapflow-duty")}
WEB_PREFIX = {"production": "app", "staging": "app", "internal": "app", "duty": "duty"}


def _load(domain=None, env=None, **overrides):
    variables = {}
    if domain is not None:
        variables["mapflow_ru"] = domain
    if env is not None:
        variables["mapflow_env"] = env
    values = {f"mapflow_next/{key}": value for key, value in overrides.items()}
    return load_config(type("S", (), {"value": lambda self, k, d=None: values.get(k, d)})(), variables)


@pytest.mark.parametrize("value", ["true", "TRUE", " True ", "tRuE\n", True])
def test_the_variable_mapflow_ru_turns_the_domain_on(value):
    assert _load(value).domain == "mapflow.ru"


@pytest.mark.parametrize("value", [None, "", "  ", "false", "False", "1", "yes", "on", "tru", "truee", "t rue",
                                   False, 1, 0])
def test_every_other_value_of_mapflow_ru_keeps_the_default_domain(value):
    assert _load(value).domain == "mapflow.ai"


@pytest.mark.parametrize("env", ENVIRONMENTS)
@pytest.mark.parametrize("domain", ["mapflow.ai", "mapflow.ru"])
def test_every_address_of_each_environment_carries_the_domain(env, domain):
    config = _load("true" if domain == "mapflow.ru" else "", env=env)
    prefix, realm = AUTH_PREFIX[env]
    base = f"https://{prefix}.{domain}/auth/realms/{realm}/protocol/openid-connect"
    web = f"https://{WEB_PREFIX[env]}.{domain}"
    assert config.domain == domain and config.env == env
    assert config.server == f"https://whitemaps-{env}.{domain}/rest"
    assert config.authorize_url == f"{base}/auth" and config.token_url == f"{base}/token"
    assert config.web_url == web and config.my_data_url == f"{web}/my-data"
    assert config.signed_in_url == f"https://app.{domain}"
    assert config.redirect_uri == "http://127.0.0.1:7070/qgis"
    links = config.links
    assert links == Links.of(domain)
    assert links.web == f"https://app.{domain}" and links.my_data == f"https://app.{domain}/my-data"
    assert links.top_up == f"https://app.{domain}/account/balance"
    assert links.ai_agent == f"https://app.{domain}/#home-top"
    assert links.api_token == f"https://app.{domain}/account/api"
    assert links.sign_up == f"https://app.{domain}"
    assert links.projects == f"https://app.{domain}/en/projects"
    assert links.team == f"https://app.{domain}/en/team"
    assert links.pricing == f"https://{domain}/pricing"
    assert links.docs == f"https://docs.{domain}/api/qgis_mapflow_next.html"
    assert links.terms == f"https://{domain}/terms-of-use-en.pdf"
    assert links.models_docs == f"https://docs.{domain}/userguides/pipelines.html"
    assert links.custom_models == f"https://{domain}/custom-models"


def test_the_default_links_are_the_addresses_the_plugin_always_had():
    links = Links.of()
    assert (links.web, links.my_data, links.top_up, links.pricing, links.ai_agent) == (
        "https://app.mapflow.ai", "https://app.mapflow.ai/my-data", "https://app.mapflow.ai/account/balance",
        "https://mapflow.ai/pricing", "https://app.mapflow.ai/#home-top")
    assert (links.api_token, links.sign_up, links.projects, links.team) == (
        "https://app.mapflow.ai/account/api", "https://app.mapflow.ai", "https://app.mapflow.ai/en/projects",
        "https://app.mapflow.ai/en/team")
    assert (links.docs, links.terms, links.models_docs, links.custom_models) == (
        "https://docs.mapflow.ai/api/qgis_mapflow_next.html", "https://mapflow.ai/terms-of-use-en.pdf",
        "https://docs.mapflow.ai/userguides/pipelines.html", "https://mapflow.ai/custom-models")
    assert Config("production", "s").signed_in_url == "https://app.mapflow.ai"
    assert Config("production", "s").links == links


@pytest.mark.parametrize("env", ENVIRONMENTS)
@pytest.mark.parametrize("on", ["", "true"])
def test_the_overrides_are_used_as_written(env, on):
    domain = "mapflow.ru" if on else "mapflow.ai"
    config = _load(on, env=env, server="https://api.mapflow.ai/rest/", auth_url="https://sso.mapflow.ai/oidc/",
                   web_url="https://web.mapflow.ai/")
    assert config.server == "https://api.mapflow.ai/rest"
    assert config.authorize_url == "https://sso.mapflow.ai/oidc/auth"
    assert config.token_url == "https://sso.mapflow.ai/oidc/token"
    assert config.web_url == "https://web.mapflow.ai" and config.my_data_url == "https://web.mapflow.ai/my-data"
    assert config.links.web == f"https://app.{domain}"      # the other links still change
    # each override alone leaves the other addresses to the domain
    only_server = _load(on, env=env, server="http://localhost:9/rest")
    assert only_server.server == "http://localhost:9/rest"
    assert only_server.token_url.startswith(f"https://{AUTH_PREFIX[env][0]}.{domain}/")
    assert only_server.web_url == f"https://{WEB_PREFIX[env]}.{domain}"
    only_auth = _load(on, env=env, auth_url="http://localhost:9/oidc")
    assert only_auth.token_url == "http://localhost:9/oidc/token"
    assert only_auth.server == f"https://whitemaps-{env}.{domain}/rest"
    only_web = _load(on, env=env, web_url="http://localhost:9/")
    assert only_web.web_url == "http://localhost:9" and only_web.my_data_url == "http://localhost:9/my-data"
    assert only_web.server == f"https://whitemaps-{env}.{domain}/rest"


@pytest.mark.parametrize("env", ENVIRONMENTS)
def test_the_saved_sign_in_is_the_same_for_both_domains(env):
    off, on = _load("", env=env), _load("true", env=env)
    assert off.token_key == on.token_key == f"credentials/{env}/api_token"
    assert off.refresh_token_key == on.refresh_token_key == f"credentials/{env}/refresh_token"
    assert off.redirect_uri == on.redirect_uri


@pytest.mark.parametrize("url, expected", [
    ("https://mapflow.ai/a", "https://mapflow.ru/a"),
    ("https://tiles.mapflow.ai/a.png", "https://tiles.mapflow.ru/a.png"),
    ("https://a.b.mapflow.ai/x", "https://a.b.mapflow.ru/x"),
    ("https://TILES.MapFlow.AI/x", "https://TILES.mapflow.ru/x"),
    ("HTTPS://tiles.mapflow.ai/x", "HTTPS://tiles.mapflow.ru/x"),
    ("http://tiles.mapflow.ai/x", "http://tiles.mapflow.ru/x"),
    ("https://tiles.mapflow.ai:8443/x", "https://tiles.mapflow.ru:8443/x"),
    ("https://user:pw@tiles.mapflow.ai/x", "https://user:pw@tiles.mapflow.ru/x"),  # pragma: allowlist secret
    ("https://tiles.mapflow.ai", "https://tiles.mapflow.ru"),
    ("https://tiles.mapflow.ai?k=v", "https://tiles.mapflow.ru?k=v"),
    ("https://tiles.mapflow.ai#frag", "https://tiles.mapflow.ru#frag"),
    ("https://tiles.mapflow.ai/p/q.tif?X-Amz-Signature=a%2Fb&x=1#f",
     "https://tiles.mapflow.ru/p/q.tif?X-Amz-Signature=a%2Fb&x=1#f"),
    ("https://tiles.mapflow.ai/p?", "https://tiles.mapflow.ru/p?"),
    ("https://tiles.mapflow.ai/a/mapflow.ai/b?u=mapflow.ai", "https://tiles.mapflow.ru/a/mapflow.ai/b?u=mapflow.ai"),
    ("https://{s}.mapflow.ai/{z}/{x}/{y}.png?k=v%2Fw", "https://{s}.mapflow.ru/{z}/{x}/{y}.png?k=v%2Fw"),
])
def test_an_address_of_the_old_domain_gets_the_new_one(url, expected):
    from mapflow_next.core.domain import with_domain
    assert with_domain(url, "mapflow.ai", "mapflow.ru") == expected


@pytest.mark.parametrize("url", [
    "https://evilmapflow.ai/a", "https://mapflow.ai.evil.com/a", "https://tiles.mapflow.ai.evil.com/a",
    "https://evil.com/mapflow.ai", "https://evil.com/?u=https://mapflow.ai/a", "https://evil.com/#mapflow.ai",
    "https://mapflow.ai@evil.com/a", "https://mapflow.ai:pw@evil.com/a",  # pragma: allowlist secret
    "https://mapflow.ai./a",
    "https://tiles.mapflow.ai./a", "ftp://tiles.mapflow.ai/a", "file://tiles.mapflow.ai/a",
    "mailto:help@mapflow.ai", "help@mapflow.ai", "//tiles.mapflow.ai/a", "/rest/a/mapflow.ai", "tiles.mapflow.ai/a",
    "", "mapflow.ai", "not an address", "https://[::1]/a", "https://[mapflow.ai]/a", "https://mapflow.ru/a",
    "https://tiles.mapflow.ai:port/a/", "javascript://tiles.mapflow.ai/%0a",
])
def test_an_address_that_is_not_of_the_old_domain_stays(url):
    from mapflow_next.core.domain import with_domain
    assert with_domain(url, "mapflow.ai", "mapflow.ru") == url


def test_the_same_domain_and_a_value_that_is_not_text_stay():
    from mapflow_next.core.domain import with_domain
    assert with_domain("https://tiles.mapflow.ai/a", "mapflow.ai", "mapflow.ai") == "https://tiles.mapflow.ai/a"
    assert with_domain(None, "mapflow.ai", "mapflow.ru") is None
    assert with_domain(b"https://tiles.mapflow.ai/a", "mapflow.ai", "mapflow.ru") == b"https://tiles.mapflow.ai/a"


def test_the_domain_function_does_not_hold_the_address_of_the_domain():
    text = (PLUGIN / "core" / "domain.py").read_text(encoding="utf-8")
    assert "mapflow.ai" not in text.lower() and "mapflow.ru" not in text.lower()


def test_the_report_names_the_domain():
    from mapflow_next.core.report import Environment, technical_text
    environment = Environment("4.0.0", "3.28.15", "5.15.3", "Linux", "production", "mapflow.ru")
    text = technical_text("E: x", "", None, environment)
    assert "Domain: mapflow.ru" in text
    assert text.index("Environment: production") < text.index("Domain: mapflow.ru")


# The plugin has one place for the default domain, `config.py`; every link comes from `Config.links`.
def rule_no_address_of_the_domain(source):
    return [(number, "an address of mapflow.ai belongs in config.py; read it from Config.links")
            for number, line in enumerate(source.splitlines(), 1) if "mapflow.ai" in line.lower()]


def rule_the_domain_rule_is_called_where_the_address_is_used(source):
    return [(number, "with_domain is called by api/http.py and qgis_bridge/layers.py only")
            for number, line in enumerate(source.splitlines(), 1) if "with_domain(" in line]


def rule_the_variable_has_no_control(source):
    return [(number, "mapflow_ru and mapflow.ru belong in config.py: the plugin has no control or text for it")
            for number, line in enumerate(source.splitlines(), 1)
            if "mapflow_ru" in line.lower() or "mapflow.ru" in line.lower()]


def _problems_outside(rule, allowed):
    problems = []
    for path in sorted(PLUGIN.rglob("*.py")):
        name = str(path.relative_to(PLUGIN))
        if name not in allowed:
            problems += [f"{name}:{number}: {why}" for number, why in rule(path.read_text(encoding="utf-8"))]
    return problems


def test_no_address_of_the_default_domain_outside_the_configuration():
    _bites(rule_no_address_of_the_domain, 'URL = "https://app.mapflow.ai/x"\n', 'URL = config.Links.of().web\n')
    _bites(rule_no_address_of_the_domain, "x = 'https://MapFlow.AI'\n", "email = 'help@geoalert.io'\n")
    assert _problems_outside(rule_no_address_of_the_domain, {"config.py"}) == []


def test_only_http_and_the_layers_apply_the_domain_rule():
    _bites(rule_the_domain_rule_is_called_where_the_address_is_used, "url = with_domain(url, a, b)\n",
           "from .domain import with_domain\n")
    assert _problems_outside(rule_the_domain_rule_is_called_where_the_address_is_used,
                             {"api/http.py", "qgis_bridge/layers.py", "core/domain.py"}) == []


def test_the_variable_mapflow_ru_has_no_control_text_or_message():
    _bites(rule_the_variable_has_no_control, 'label = "mapflow_ru"\n', "label = 'Region'\n")
    _bites(rule_the_variable_has_no_control, "text = 'use mapflow.ru'\n", "text = 'use the proxy'\n")
    assert _problems_outside(rule_the_variable_has_no_control, {"config.py"}) == []


def test_pkce_and_authorize_url():
    import base64
    import hashlib
    from urllib.parse import parse_qs, urlsplit
    verifier, challenge = oauth.pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert challenge == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    url = oauth.authorize_url("https://auth/x/auth", "qgis", "http://127.0.0.1:7070/qgis", "st", challenge)
    query = parse_qs(urlsplit(url).query)
    assert query["redirect_uri"] == ["http://127.0.0.1:7070/qgis"] and query["code_challenge_method"] == ["S256"]
    assert "scope" not in query


def test_reading_the_redirect():
    def head(target):
        return f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1:7070\r\n\r\n".encode()
    assert oauth.read_redirect(head("/qgis?state=s1&code=abc"), "/qgis", "s1") == oauth.Redirect("code", "abc")
    assert oauth.read_redirect(head("/qgis?state=s2&code=abc"), "/qgis", "s1").kind == "stale"
    assert oauth.read_redirect(head("/qgis?code=abc"), "/qgis", "s1").kind == "stale"
    assert oauth.read_redirect(head("/qgis?state=\u00e9&code=abc"), "/qgis", "s1").kind == "stale"
    denied = oauth.read_redirect(head("/qgis?state=s1&error=access_denied"), "/qgis", "s1")
    assert denied == oauth.Redirect("error", "access_denied")
    assert oauth.read_redirect(head("/favicon.ico"), "/qgis", "s1").kind == "other"
    assert oauth.read_redirect(b"POST /qgis?state=s1&code=a HTTP/1.1\r\n\r\n", "/qgis", "s1").kind == "other"
    answer = oauth.http_response("302 Found", location="https://app.mapflow.ai")
    assert answer.startswith(b"HTTP/1.1 302 Found\r\n") and b"\r\nLocation: https://app.mapflow.ai\r\n" in answer


def test_tokens():
    tokens = oauth.Tokens.from_response({"access_token": "a", "refresh_token": "r", "expires_in": 300}, now=0)
    assert tokens.refresh_delay() == 240
    renewed = oauth.Tokens.from_response({"access_token": "b", "expires_in": 30}, previous_refresh="r", now=0)
    assert renewed.refresh == "r" and renewed.refresh_delay() == 24
    with pytest.raises(ValueError):
        oauth.Tokens.from_response({"error": "invalid_grant"})


def test_zoom_choices_and_recommendation():
    from mapflow_next.core.models import DataProvider
    from mapflow_next.core.scenarios import Catalogue, recommended_zoom
    wide = DataProvider.from_api({"name": "wide", "price": [{"zoom": z, "priceSqKm": z} for z in range(12, 23)]})
    assert wide.zooms == [17, 18, 19, 20, 21]
    assert wide.nearest_zoom(14) == 17 and wide.nearest_zoom(22) == 21
    low = DataProvider.from_api({"name": "low", "price": [{"zoom": 15, "priceSqKm": 1}, {"zoom": 16, "priceSqKm": 2}]})
    assert low.zooms == [16]
    assert DataProvider.from_api({"name": "free"}).zooms == [17, 18, 19, 20, 21]
    catalogue = Catalogue.load(RESOURCES / "scenarios")
    assert recommended_zoom(catalogue.get("heights")) == 19
    assert recommended_zoom(catalogue.get("forest")) == 18
    assert recommended_zoom(None) == 18


def test_project_sharing_and_numbers():
    from mapflow_next.core.models import Project, Role
    shared = Project.from_api({"id": "p", "name": "Harbor", "description": "  Port  ",
                               "processingCounts": {"succeeded": 12, "failed": 1},
                               "updated": "2026-11-05T09:00:00Z",
                               "shareProject": {"owners": [{"email": "me@example.com"}],
                                                "users": [{"email": "ana@example.com", "role": "contributor"}]}},
                              "me@example.com")
    assert shared.shared and shared.members == 1 and shared.role is Role.owner
    assert shared.description == "Port" and shared.succeeded == 12 and shared.failed == 1 and shared.updated
    theirs = Project.from_api({"id": "q", "name": "Theirs", "shareProject": {"owners": [{"email": "boss@example.com"}],
                                                                             "users": []}}, "me@example.com")
    assert theirs.shared and theirs.role is Role.readonly
    mine = Project.from_api({"id": "r", "name": "Mine"}, "me@example.com")
    assert not mine.shared


def test_collections_and_images():
    from mapflow_next.core.models import Mosaic, MosaicImage
    assert Mosaic.from_api({"id": "m", "name": "A"}).image_count is None
    assert Mosaic.from_api({"id": "m", "name": "A", "status_summary": {"total": 3}}).image_count == 3
    image = MosaicImage.from_api({"id": "i", "mosaic_id": "m", "filename": "a.tif", "preview_url_s": "u",
                                  "file_size": 10, "meta_data": {"pixel_size": [0.15, 0.15]}})
    assert image.filename == "a.tif" and image.pixel_size == 0.15 and image.preview_s == "u"
    from mapflow_next.core.draft import ImageryChoice
    one = ImageryChoice.from_mosaic("m", "A", "i", "a.tif")
    # one image goes as imageIds alone: the API rejects mosaicId and imageIds together
    assert one.source_params() == {"myImagery": {"imageIds": ["i"]}} and one.label == "A · a.tif"
    assert ImageryChoice.from_mosaic("m", "A").source_params() == {"myImagery": {"mosaicId": "m"}}


def test_collection_tags():
    from mapflow_next.core.models import Mosaic
    assert Mosaic.from_api({"id": "m", "name": "A", "tags": ["a", "b"]}).tags == ["a", "b"]
    assert Mosaic.from_api({"id": "m", "name": "A"}).tags == []
    assert Mosaic.from_api({"id": "m", "name": "A", "tags": "a"}).tags == []
    assert Mosaic.from_api({"id": "m", "name": "A", "tags": ["a", "", None, 3, "b"]}).tags == ["a", "b"]


def test_imagery_choice_follows_a_renamed_collection():
    from mapflow_next.core.draft import ImageryChoice
    whole = ImageryChoice.from_mosaic("m", "Old")
    whole.with_collection_name("Old", "New")
    assert whole.label == "New"
    one = ImageryChoice.from_mosaic("m", "Old", "i", "a.tif")
    one.with_collection_name("Old", "New")
    assert one.label == "New · a.tif" and one.source_params() == {"myImagery": {"imageIds": ["i"]}}
    other = ImageryChoice.from_mosaic("m", "Something")
    other.with_collection_name("Old", "New")
    assert other.label == "Something"


def _swallows_checked(handler, methods) -> bool:
    """Would `checked` (passed by some PyQt builds) land in a parameter that has a default value?"""
    import ast
    if isinstance(handler, ast.Lambda):
        params = handler.args.args
        return (bool(params) and not handler.args.vararg and params[0].arg != "_"
                and len(handler.args.defaults) == len(params))
    if isinstance(handler, ast.Attribute) and isinstance(handler.value, ast.Name) and handler.value.id == "self":
        method = methods.get(handler.attr)
        if method is None:
            return False
        params = method.args.args[1:]
        if params and params[0].arg == "checked":
            return False                    # meant to receive it (a checkable action)
        return bool(params) and not method.args.vararg and len(method.args.defaults) == len(params)
    return False


def test_no_handlers_that_swallow_qt_arguments():
    """Qt's clicked/triggered carry `checked`, and some PyQt builds hand it to the handler. A handler whose
    first parameter has a default then gets False instead of its value, and a signal's emit() given to a
    menu rejects the extra argument: the button or the menu item does nothing (it happened to “Other
    ways to sign in” and to the account menu). Handlers take `*_`, or `_=False` first."""
    import ast
    root = Path(__file__).resolve().parents[1] / "mapflow_next"
    problems = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        methods = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            where = f"{path.relative_to(root)}:{node.lineno}"
            func = node.func
            if func.attr == "connect" and isinstance(func.value, ast.Attribute) \
                    and func.value.attr in ("clicked", "triggered", "toggled") and node.args:
                handler = node.args[0]
                if _swallows_checked(handler, methods):
                    problems.append(f"{where}: handler takes `checked` into a defaulted parameter")
                if func.value.attr == "triggered" and isinstance(handler, ast.Attribute) and handler.attr == "emit":
                    problems.append(f"{where}: a menu action connected straight to a signal's emit")
            if func.attr == "addAction" and len(node.args) >= 2:
                handler = node.args[-1]
                if isinstance(handler, ast.Attribute) and handler.attr == "emit":
                    problems.append(f"{where}: a menu action connected straight to a signal's emit")
                elif _swallows_checked(handler, methods):
                    problems.append(f"{where}: menu handler takes `checked` into a defaulted parameter")
    assert not problems, "\n".join(problems)


PLUGIN = Path(__file__).resolve().parents[1] / "mapflow_next"

# Each rule of docs/DEVELOPMENT.md § "QGIS 3 and QGIS 4" is a function that takes the source of one file and returns
# problems, as (line, text). RULE_ALLOWED lists the files a rule does not apply to.
EVENT_NAMES = {"event", "e", "ev", "evt"}


def _lines(source, pattern, why):
    import re
    return [(number, why) for number, line in enumerate(source.splitlines(), 1) if re.search(pattern, line)]


def rule_qgis_pyqt(source):
    return _lines(source, r"^\s*(from|import) PyQt[56]\b", "import from qgis.PyQt, not PyQt5/PyQt6 directly")


def rule_scoped_qgis_enums(source):
    return _lines(source, r"\bQgis\.(Info|Warning|Critical|Success)\b", "use Qgis.MessageLevel.<level>")


def rule_exec(source):
    return _lines(source, r"\.exec_\(", "exec_() is gone in PyQt6: use exec()")


def rule_removed_in_qt6(source):
    return _lines(source, r"\bQRegExp\b|\bQDesktopWidget\b|\.desktop\(\)", "removed in Qt 6")


def _calls(source, method):
    import ast
    return [node for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == method]


def rule_menu_actions(source):
    """addAction(text, slot) and addAction(icon, text[, slot]) differ between Qt 5 and Qt 6. Allowed: one argument
    that is not a text literal (a QAction), and QLineEdit.addAction(icon, QLineEdit.ActionPosition.*)."""
    import ast
    problems = []
    for call in _calls(source, "addAction"):
        args = call.args
        if len(args) == 1:
            fine = not (isinstance(args[0], ast.JoinedStr) or isinstance(args[0], ast.Constant))
        else:
            fine = len(args) == 2 and "ActionPosition" in ast.unparse(args[1])
        if not fine:
            problems.append((call.lineno, "build menu items as QActions with widgets.menu_action"))
    return problems


def rule_event_pos(source):
    """pos() is gone from mouse events in Qt 6, as are globalPos(), localPos(), screenPos() and windowPos()."""
    import ast
    problems = []
    for method in ("pos", "globalPos", "localPos", "screenPos", "windowPos"):
        for call in _calls(source, method):
            receiver = call.func.value
            name = receiver.id if isinstance(receiver, ast.Name) else getattr(receiver, "attr", "")
            if method != "pos" or name in EVENT_NAMES or name.endswith("event"):
                problems.append((call.lineno, f"read mouse positions through widgets.event_pos, not {method}()"))
    return problems


def rule_geometry_types(source):
    return _lines(source,
                  r"\bQgsWkbTypes\.\w+Geometry\b|\bQgis\.GeometryType\b|\bQgsMapLayerType\b|\bQgis\.LayerType\b",
                  "use the geometry and layer types in qgis_bridge/compat.py")


def rule_svg_widget(source):
    return _lines(source, r"\bQSvgWidget\b", "QSvgWidget belongs in ui/icons.py, which imports it from either place")


def svg_imports_of_icons(source):
    """ui/icons.py: QSvgWidget from QtSvg (Qt 5) and from QtSvgWidgets (Qt 6)."""
    return [(1, f"ui/icons.py must import QSvgWidget from {module}") for module in ("QtSvg", "QtSvgWidgets")
            if f"qgis.PyQt.{module} import QSvgWidget" not in source]


RULES = {
    "qgis.PyQt": (rule_qgis_pyqt, {"ui/icons.py"}),          # icons.py: the QSvgWidget fallback
    "scoped enums": (rule_scoped_qgis_enums, set()),
    "exec": (rule_exec, set()),
    "removed": (rule_removed_in_qt6, set()),
    "menu actions": (rule_menu_actions, {"ui/widgets.py"}),
    "event_pos": (rule_event_pos, {"ui/widgets.py"}),
    "compat": (rule_geometry_types, {"qgis_bridge/compat.py"}),
    "svg": (rule_svg_widget, {"ui/icons.py"}),
}


def _tree_problems(rule_name):
    rule, allowed = RULES[rule_name]
    problems = []
    for path in sorted(PLUGIN.rglob("*.py")):
        name = str(path.relative_to(PLUGIN))
        if name not in allowed:
            problems += [f"{name}:{number}: {why}" for number, why in rule(path.read_text(encoding="utf-8"))]
    return problems


def _bites(rule, bad, good):
    """The rule reports the bad snippet and accepts the good one."""
    assert rule(bad), f"{rule.__name__} does not report: {bad}"
    assert not rule(good), f"{rule.__name__} reports: {good}"


def imported_modules(source, module):
    """The absolute dotted names a file imports, as (line, name). `module` is the dotted name of the file."""
    import ast
    package = module.rsplit(".", 1)[0]
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names += [(node.lineno, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parent = package.split(".")[:len(package.split(".")) - (node.level - 1)]
                base = ".".join(parent + ([node.module] if node.module else []))
            names.append((node.lineno, base))
            names += [(node.lineno, f"{base}.{alias.name}") for alias in node.names]
    return names


def rule_ui_imports_no_service(source, module="mapflow_next.ui.page"):
    return sorted({(number, "ui/ must not import services/: a page renders what it is given")
                   for number, name in imported_modules(source, module)
                   if name == "mapflow_next.services" or name.startswith("mapflow_next.services.")})


def rule_controller_no_http(source, module="mapflow_next.controller"):
    import ast
    problems = [(number, "the controller reaches requests through api/client.py, not Http")
                for number, name in imported_modules(source, module)
                if name == "mapflow_next.api.http" or name.startswith("mapflow_next.api.http.")]
    problems += [(node.lineno, "the controller reaches requests through api/client.py, not `.http`")
                 for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Attribute) and node.attr == "http"]
    return sorted(set(problems))


def test_planned_processing_from_api():
    row = PlannedProcessing.from_api(planned_json("tpl-1", "Harbor watch", "SEARCHING", "project-9"))
    assert (row.id, row.name, row.status, row.project_id) == ("tpl-1", "Harbor watch", "SEARCHING", "project-9")
    bare = PlannedProcessing.from_api({"id": "tpl-2", "name": None, "status": None})
    assert (bare.id, bare.name, bare.status, bare.project_id) == ("tpl-2", "", "", "")


def test_planned_processings_list_is_tolerant():
    rows = planned_processings([planned_json("b", "Two"), "text", None, {"name": "no id"}, {"id": ""},
                                planned_json("a", "One")])
    assert [r.id for r in rows] == ["b", "a"]
    for answer in (None, {}, {"id": "x"}, "x", 5):
        assert planned_processings(answer) == [], answer


def test_planned_processing_status_text_and_tone():
    def row(status):
        return PlannedProcessing("id", "n", status)
    expected = {"SEARCHING": ("Searching", "run"), "Failed": ("Failed", "err"), "Created": ("Created", "gray"),
                "": ("", "gray"), "Some_NEW_value": ("Some new value", "gray"), "failed": ("Failed", "err")}
    for status, (text, tone) in expected.items():
        assert (row(status).status_text, row(status).status_tone) == (text, tone), status


def test_client_reads_only_the_projects_planned_processings():
    """spec/002_F § Plugin behaviour in Mapflow Next: the one endpoint, GET /processings/template/project/{id}."""
    client = (PLUGIN / "api" / "client.py").read_text(encoding="utf-8")
    assert client.count("processings/template") == 1
    assert 'self.http.get(f"processings/template/project/{project_id}"' in client
    code = [*(PLUGIN / "api").glob("*.py"), *(PLUGIN / "services").glob("*.py"), PLUGIN / "controller.py"]
    others = [path.name for path in code if path.name != "client.py" and "template" in path.read_text("utf-8")]
    assert not others, others


def test_ui_imports_no_service():
    ui = "mapflow_next.ui.page"
    for bad in ("from ..services.results import FILES\n", "from .. import services\n",
                "import mapflow_next.services.results\n", "from mapflow_next.services import results\n"):
        _bites(lambda source: rule_ui_imports_no_service(source, ui), bad, "from .. import config\n")
    for good in ("from .. import config\n", "from ..core.guard import guarded\n", "from . import theme\n",
                 "from ..settings import default_output_dir\n"):
        assert not rule_ui_imports_no_service(good, ui), good
    problems = []
    for path in sorted((PLUGIN / "ui").rglob("*.py")):
        module = ".".join(("mapflow_next",) + path.relative_to(PLUGIN).with_suffix("").parts)
        problems += [f"{path.relative_to(PLUGIN)}:{number}: {why}"
                     for number, why in rule_ui_imports_no_service(path.read_text(encoding="utf-8"), module)]
    assert not problems, "\n".join(problems)


def test_controller_does_not_call_http():
    for bad in ("self.api.http.abort(1)\n", "x = api.http\n", "from .api.http import Http\n",
                "from .api import http\n"):
        _bites(rule_controller_no_http, bad, "self.api.abort(1)\n")
    for good in ("self.api.abort(1)\n", "from .api.client import MapflowApi\n",
                 "# Http logs the failure\nx = 'Http'\n"):
        assert not rule_controller_no_http(good), good
    source = (PLUGIN / "controller.py").read_text(encoding="utf-8")
    problems = [f"controller.py:{number}: {why}" for number, why in rule_controller_no_http(source)]
    assert not problems, "\n".join(problems)


def rule_service_has_stop(source, only=None):
    """The classes of a file that derive from QObject and define no `stop` method. `only` names the one class."""
    import ast
    problems = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ClassDef) or (only and node.name != only):
            continue
        bases = {base.id if isinstance(base, ast.Name) else getattr(base, "attr", "") for base in node.bases}
        methods = {item.name for item in node.body if isinstance(item, ast.FunctionDef)}
        if "QObject" in bases and "stop" not in methods:
            problems.append((node.lineno, node.name))
    return sorted(problems)


def test_every_service_has_stop():
    bad = "class X(QObject):\n    def __init__(self):\n        pass\n"
    good = bad + "    def stop(self):\n        pass\n"
    _bites(rule_service_has_stop, bad, good)
    assert not rule_service_has_stop("class X:\n    def __init__(self):\n        pass\n")
    assert not rule_service_has_stop("@dataclass\nclass X(Base):\n    a: int = 0\n")
    assert not rule_service_has_stop("class Y(QObject):\n    pass\n", only="X")
    checked = [(path, None) for path in sorted(PLUGIN.glob("services/*.py"))] + [(PLUGIN / "api" / "http.py", "Http")]
    problems = []
    for path, only in checked:
        problems += [f"{path.relative_to(PLUGIN)}:{name}: no stop()"
                     for _number, name in rule_service_has_stop(path.read_text(encoding="utf-8"), only)]
    assert not problems, "\n".join(problems)


def test_qt_is_imported_only_through_qgis_pyqt():
    _bites(rule_qgis_pyqt, "from PyQt6.QtCore import Qt\n", "from qgis.PyQt.QtCore import Qt\n")
    _bites(rule_qgis_pyqt, "import PyQt5\n", "import qgis.PyQt\n")
    assert not _tree_problems("qgis.PyQt")


def test_enum_names_are_scoped():
    """QGIS's own enums; tools/qt6_check.py checks the Qt ones (it needs PyQt6)."""
    _bites(rule_scoped_qgis_enums, "level = Qgis.Critical\n", "level = Qgis.MessageLevel.Critical\n")
    assert not _tree_problems("scoped enums")


def test_exec_is_not_exec_underscore():
    _bites(rule_exec, "menu.exec_(pos)\n", "menu.exec(pos)\n")
    assert not _tree_problems("exec")


def test_nothing_removed_in_qt6_is_used():
    _bites(rule_removed_in_qt6, "x = QRegExp('a')\n", "x = QRegularExpression('a')\n")
    _bites(rule_removed_in_qt6, "QApplication.desktop()\n", "QApplication.primaryScreen()\n")
    assert not _tree_problems("removed")


def test_menu_items_are_qactions():
    _bites(rule_menu_actions, "menu.addAction(icon, 'Open', handler)\n", "menu.addAction(action)\n")
    _bites(rule_menu_actions, "menu.addAction('Open', handler)\n", "toolbar.addAction(self.action)\n")
    _bites(rule_menu_actions, "menu.addAction('Open')\n", "menu.addAction(action)\n")
    _bites(rule_menu_actions, "menu.addAction(icons.icon('x'), 'Open')\n",
           "self.search.addAction(icon, QLineEdit.ActionPosition.LeadingPosition)\n")
    assert not _tree_problems("menu actions")


def test_mouse_positions_come_from_event_pos():
    _bites(rule_event_pos, "def f(event):\n    return event.pos()\n", "def f(event):\n    return event_pos(event)\n")
    _bites(rule_event_pos, "x = ev.globalPos()\n", "x = widget.pos()\n")
    _bites(rule_event_pos, "x = self.mouse_event.pos()\n", "x = QCursor.pos()\n")
    assert not _tree_problems("event_pos")


def test_geometry_and_layer_types_come_from_compat():
    _bites(rule_geometry_types, "g = QgsWkbTypes.PolygonGeometry\n", "g = POLYGON_GEOMETRY\n")
    _bites(rule_geometry_types, "g = Qgis.GeometryType.Polygon\n", "g = compat.POLYGON_GEOMETRY\n")
    _bites(rule_geometry_types, "t = QgsMapLayerType.VectorLayer\n", "t = VECTOR_LAYER\n")
    _bites(rule_geometry_types, "t = Qgis.LayerType.Raster\n", "t = RASTER_LAYER\n")
    assert not _tree_problems("compat")


def test_qsvgwidget_is_imported_from_either_place_in_icons_only():
    _bites(rule_svg_widget, "from qgis.PyQt.QtSvg import QSvgWidget\n", "from qgis.PyQt.QtSvg import QSvgRenderer\n")
    both = ("try:\n    from qgis.PyQt.QtSvg import QSvgWidget\nexcept ImportError:\n"
            "    from qgis.PyQt.QtSvgWidgets import QSvgWidget\n")
    _bites(svg_imports_of_icons, "from qgis.PyQt.QtSvg import QSvgWidget\n", both)
    _bites(svg_imports_of_icons, "from qgis.PyQt.QtSvgWidgets import QSvgWidget\n", both)
    assert not _tree_problems("svg")
    assert not svg_imports_of_icons((PLUGIN / "ui" / "icons.py").read_text(encoding="utf-8"))


def test_code_runs_on_qt5_and_qt6():
    """QGIS 3 runs Qt 5 and QGIS 4 runs Qt 6; metadata.txt declares both."""
    metadata = (PLUGIN / "metadata.txt").read_text(encoding="utf-8")
    assert "qgisMaximumVersion=4.99" in metadata and "qgisMinimumVersion=3.28" in metadata


# Each rule of docs/DEVELOPMENT.md § "QGIS 3 and QGIS 4": the start of its bullet -> what checks it. A rule
# there without a key here fails test_every_readme_qt_rule_has_a_check.
QT_RULES_DOC = Path(__file__).resolve().parents[1] / "docs" / "DEVELOPMENT.md"
README_RULE_CHECKS = {
    "Import Qt only through `qgis.PyQt`": "test_qt_is_imported_only_through_qgis_pyqt",
    "Use scoped enum names": "tools/qt6_check.py",             # Qt enums and enums read from an object
    "Use `exec()`": "test_exec_is_not_exec_underscore",
    "Build menu items as `QAction`s": "test_menu_items_are_qactions",
    "Read mouse positions through `widgets.event_pos`": "test_mouse_positions_come_from_event_pos",
    "Take geometry types from `qgis_bridge/compat.py`": "test_geometry_and_layer_types_come_from_compat",
    "`QSvgWidget` moved to `QtSvgWidgets`": "test_qsvgwidget_is_imported_from_either_place_in_icons_only",
}


def readme_qt_rules(text):
    """The bullets of docs/DEVELOPMENT.md § "QGIS 3 and QGIS 4" between "check these rules:" and the --fix
    line."""
    section = text.split("check these rules:", 1)[1].split("Run `tools/qt6_check.py --fix`", 1)[0]
    rules = []
    for line in section.splitlines():
        if line.startswith("- "):
            rules.append(line[2:].strip())
        elif line.startswith("  ") and rules:
            rules[-1] += " " + line.strip()
    return rules


def unchecked_readme_rules(text):
    return [rule for rule in readme_qt_rules(text) if not any(rule.startswith(key) for key in README_RULE_CHECKS)]


def test_every_readme_qt_rule_has_a_check():
    readme = QT_RULES_DOC.read_text(encoding="utf-8")
    assert len(readme_qt_rules(readme)) == len(README_RULE_CHECKS) == 7
    assert not unchecked_readme_rules(readme)
    for check in README_RULE_CHECKS.values():          # a named test exists; the tool is a file
        assert check in globals() or (Path(__file__).resolve().parents[1] / check).is_file(), check
    fix_line = "Run `tools/qt6_check.py --fix`"
    added = readme.replace(fix_line, "- Never do a new thing.\n\n" + fix_line)
    assert unchecked_readme_rules(added) == ["Never do a new thing."]


def test_ledger_of_critical_messages():
    from tests.ledger import Ledger
    ledger = Ledger()
    assert ledger.unexpected() == []
    ledger.record("bar", "Something went wrong: x")
    ledger.record("log", "Traceback ... x")
    ledger.record("bar", "Layer has no images")
    assert ledger.unexpected() == ["bar: Something went wrong: x", "log: Traceback ... x", "bar: Layer has no images"]
    assert ledger.expect("has no images") == 1
    assert ledger.expect("has no images") == 0               # an entry is expected once
    assert ledger.expect("nothing like it") == 0
    assert ledger.unexpected() == ["bar: Something went wrong: x", "log: Traceback ... x"]
    assert ledger.expect("x") == 2 and ledger.unexpected() == []
    ledger.record("bar", "has no images")                    # a later message is not covered by an earlier declaration
    assert ledger.unexpected() == ["bar: has no images"]


def test_a_missing_qgis_fails_in_the_test_images_and_skips_elsewhere(tmp_path):
    from tests.image_check import missing_qgis_outcome
    marker = tmp_path / "dockerenv"
    marker.write_text("")
    app = Path("/app")
    assert missing_qgis_outcome(app, markers=[str(marker)]) == "fail"
    assert missing_qgis_outcome(app, markers=[str(tmp_path / "absent")]) == "skip"      # a host that has /app
    assert missing_qgis_outcome(tmp_path, markers=[str(marker)]) == "skip"             # another container


def test_update_check_reads_the_plugin_installer_record():
    from mapflow_next.core.updates import LATEST, NOT_LISTED, UPDATE, assess, version_key
    assert version_key("4.0.10") > version_key("4.0.9") > version_key("4.0")
    assert version_key("4.1.0") > version_key("4.1.0-beta") and version_key("4.0") == version_key("4.0.0")
    # QGIS 3.34+: stable and experimental versions listed apart; experimental counts only when allowed
    record = {"version_available_stable": "4.0.0", "version_available_experimental": "4.1.0-beta"}
    assert assess("4.0.0", record, True, True).state == UPDATE
    assert assess("4.0.0", record, True, True).available == "4.1.0-beta"
    assert assess("4.0.0", record, False, True).state == LATEST
    assert assess("4.1.0", record, True, True).state == LATEST          # newer than the repository
    # QGIS before 3.34: one version and an experimental flag
    old = {"version_available": "4.2.0", "experimental": True}
    assert assess("4.0.0", old, True, True).available == "4.2.0"
    hidden = assess("4.0.0", old, False, True)
    assert hidden.state == NOT_LISTED and hidden.experimental_hidden
    zip_install = assess("4.0.0", None, True, True)
    assert zip_install.state == NOT_LISTED and not zip_install.experimental_hidden


def test_processing_meta_like_the_current_plugin():
    from mapflow_next.core.draft import ImageryChoice, processing_meta
    assert processing_meta(ImageryChoice.from_mosaic("m", "A"), "4.0.0") == {
        "source-app": "qgis", "source": "my imagery", "version": "4.0.0"}
    payload = _draft().payload("project-1", "4.0.0")
    assert all(isinstance(v, str) for v in payload["meta"].values()) and payload["meta"]["source-app"] == "qgis"


def test_my_imagery_coverage():
    """With My imagery, only the part of the area inside the imagery is processed and billed, and an
    area outside it blocks the run."""
    from mapflow_next.core.draft import AreaOfInterest, Coverage
    draft = _draft()
    whole = draft.aoi
    inside = AreaOfInterest(name=whole.name,
                            geometry={"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
                            area_km2=whole.area_km2 / 4, max_bbox_km2=whole.area_km2 / 4, polygons=1)
    draft.coverage = Coverage("centre.tif", True, inside)
    assert draft.processed_area is inside
    assert draft.payload("project-1")["geometry"] == inside.geometry
    assert draft.estimate().billed_km2 == max(inside.area_km2, 1.0)
    draft.coverage = Coverage("centre.tif", False, None)
    assert draft.processed_area is whole
    assert any(i.field == "area" and "doesn't overlap “centre.tif”" in i.text for i in draft.issues(None, None))
    draft.coverage = None
    assert not any("overlap" in i.text for i in draft.issues(None, None))


def test_catalog_coverage():
    """With one catalog image chosen, only the part of the area inside the image's footprint is processed,
    measured against the limits and the provider's minimum, and an area outside it blocks the run."""
    from mapflow_next.core.draft import AreaOfInterest, Coverage
    project = Project.from_api(PROJECT, "me@example.com")          # aoi_area_limit_km2 == 100
    draft = _draft(area=150)
    whole = draft.aoi
    inside = AreaOfInterest(name=whole.name,
                            geometry={"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
                            area_km2=20, max_bbox_km2=25, polygons=1)
    draft.imagery = ImageryChoice.from_catalog("img-9", "maxar", 18, "Maxar scene")
    status = UserStatus.from_api(STATUS)
    assert any(i.field == "area" for i in draft.issues(project, status))      # the whole area is over the limit
    draft.coverage = Coverage("Maxar scene", True, inside)
    assert draft.processed_area is inside
    assert draft.payload("project-1")["geometry"] == inside.geometry
    assert not any(i.field == "area" for i in draft.issues(project, status))  # the part inside is not
    # the provider's smallest order is judged on the part inside
    draft.imagery = ImageryChoice.from_catalog("img-9", "maxar", 18, "Maxar scene", min_area_km2=25)
    small = [i for i in draft.issues(project, status) if i.code == MIN_ORDER]
    assert small and "sells at least 25.00 km²" in small[0].text and "20.00 km²" in small[0].text
    assert small[0].field == "area" and small[0].text.endswith("Choose a larger area or confirm to enlarge it "
                                                               "automatically.")
    assert draft.min_order(status) == (25.0, "Maxar")
    draft.coverage = None
    assert not [i for i in draft.issues(project, status) if i.code == MIN_ORDER]    # the whole area is above it
    draft.coverage = Coverage("Maxar scene", False, None)
    assert draft.processed_area is whole
    assert any(i.field == "area" and "doesn't overlap “Maxar scene”" in i.text
               for i in draft.issues(project, status))


# ---------- the guard (spec/006 § The guard) ----------

@pytest.fixture
def reporter():
    """Install a reporter that records its calls; the previous one comes back after the test."""
    from mapflow_next.core import guard
    saved, calls = guard._reporter, []
    guard.set_reporter(lambda exc, details, request: calls.append((exc, details, request)))
    yield calls
    guard._reporter = saved


def test_guard_returns_its_default_when_the_call_raises(reporter):
    from mapflow_next.core.guard import guarded

    @guarded(default=False)
    def filter_event(value):
        return 1 / value

    assert filter_event(2) == 0.5
    assert filter_event(0) is False
    assert len(reporter) == 1


def test_guard_returns_the_value_and_swallows_an_exception(reporter):
    from mapflow_next.core.guard import guarded

    def divide(a, b):
        return a / b

    assert guarded(divide)(6, 3) == 2
    assert reporter == []
    assert guarded(divide)(1, 0) is None
    assert len(reporter) == 1
    exc, details, request = reporter[0]
    assert request is None
    assert isinstance(exc, ZeroDivisionError)
    assert "ZeroDivisionError" in details and "divide" in details and "Traceback" in details


def test_guard_does_not_swallow_a_system_exit(reporter):
    from mapflow_next.core.guard import guarded

    def stop():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        guarded(stop)()
    assert reporter == []


def test_guard_without_a_reporter_writes_to_stderr(capsys):
    from mapflow_next.core import guard
    saved = guard._reporter
    guard._reporter = None
    try:
        assert guard.guarded(lambda: 1 / 0)() is None
    finally:
        guard._reporter = saved
    assert "ZeroDivisionError" in capsys.readouterr().err


def test_guard_survives_a_reporter_that_raises(capsys):
    from mapflow_next.core import guard
    saved = guard._reporter

    def broken(exc, details, request):
        raise RuntimeError("reporter is broken")

    guard.set_reporter(broken)
    try:
        assert guard.guarded(lambda: 1 / 0)() is None
    finally:
        guard._reporter = saved
    assert "ZeroDivisionError" in capsys.readouterr().err


def test_clear_reporter_leaves_another_reporter_alone(reporter):
    from mapflow_next.core import guard
    installed = guard._reporter
    guard.clear_reporter(lambda exc, details, request: None)
    assert guard._reporter is installed
    guard.clear_reporter(installed)
    assert guard._reporter is None


def test_a_bound_method_is_cleared_by_an_equal_bound_method():
    from mapflow_next.core import guard

    class Owner:
        def report(self, exc, details, request):
            pass

    saved, owner = guard._reporter, Owner()
    try:
        guard.set_reporter(owner.report)
        guard.clear_reporter(owner.report)           # a new bound-method object each time
        assert guard._reporter is None
    finally:
        guard._reporter = saved


def test_guard_drops_the_arguments_the_slot_does_not_take(reporter):
    """`clicked(bool)` reaches `lambda: ...` in PyQt because PyQt retries with fewer arguments; the wrapper must
    not hide that."""
    from mapflow_next.core.guard import guarded
    calls = []
    guarded(lambda: calls.append("none"))(False)
    guarded(lambda *args: calls.append(args))(False, 1)
    guarded(lambda one: calls.append(one))(7, "extra")
    guarded(lambda one, two=2: calls.append((one, two)))(1)
    guarded(lambda one, **kw: calls.append((one, kw)))(1, other=3)
    assert calls == ["none", (False, 1), 7, (1, 2), (1, {"other": 3})]
    assert reporter == []


def test_a_guarded_method_stays_a_bound_method(reporter):
    from mapflow_next.core.guard import guarded

    class Page:
        def __init__(self):
            self.seen = []

        @guarded
        def slot(self):
            self.seen.append("slot")

        @guarded
        def one(self, value):
            self.seen.append(value)

        @guarded
        def boom(self, *_):
            raise ValueError("boom")

    page = Page()
    assert page.slot.__self__ is page and page.slot.__name__ == "slot"
    page.slot(True)                  # the `checked` that the slot does not take
    page.one(5, 6)
    assert page.seen == ["slot", 5]
    page.boom(1)
    assert [str(call[0]) for call in reporter] == ["boom"] and "Page.boom" in reporter[0][1]


def test_guard_works_on_partials_and_other_objects_methods(reporter):
    from functools import partial
    from mapflow_next.core.guard import guarded

    def add(key, value):
        return key + value

    assert guarded(partial(add, 1))(2, "extra") == 3
    assert guarded([].append)(1) is None and reporter == []      # a builtin: no signature to read, all arguments


def test_transient_and_permanent_failures():
    from mapflow_next.core.failures import is_transient
    for kind in ("offline", "proxy", "timeout", "server"):
        assert is_transient(kind, None), kind
    assert is_transient("server", 503)
    # Another 4xx asks the same question again: permanent
    for status in (400, 422, 429):
        assert not is_transient("client", status)
    assert not is_transient("forbidden", 403) and not is_transient("not_found", 404)
    # A Qt connection error `classify` has no name for carries no status: the connection, not the request
    assert is_transient("client", None)
    # Handled elsewhere: the session's (auth), the guard's (plugin), nobody's (cancelled)
    assert not any(is_transient(kind, None) for kind in ("auth", "plugin", "cancelled"))


def test_a_timer_keeps_its_schedule_through_a_401():
    from mapflow_next.core.failures import DROP, PollFailures, keeps_schedule
    assert keeps_schedule("auth", 401)
    for kind, status in (("server", 503), ("timeout", None), ("offline", None), ("proxy", None), ("client", None)):
        assert keeps_schedule(kind, status), kind
    for kind, status in (("forbidden", 403), ("not_found", 404), ("client", 400), ("plugin", None),
                         ("cancelled", None)):
        assert not keeps_schedule(kind, status), kind
    poll = PollFailures(3)
    assert poll.failed("auth", 401) == DROP and poll.count == 0 and not poll.stopped


def test_strongest_trigger_wins():
    from mapflow_next.core.failures import LOAD, POLL, USER, stronger
    assert stronger(POLL, LOAD) == LOAD and stronger(LOAD, USER) == USER and stronger(USER, POLL) == USER
    assert stronger(None, POLL) == POLL and stronger(None, None) is None


def test_poll_failures_are_told_once_per_run():
    from mapflow_next.core.failures import ALERT, DROP, PollFailures
    poll = PollFailures(3)
    assert [poll.failed("server", 503), poll.failed("timeout"), poll.failed("offline")] == [DROP, DROP, ALERT]
    assert [poll.failed("server", 503), poll.failed("server", 503)] == [DROP, DROP]     # said once
    poll.succeeded()
    assert poll.count == 0
    assert [poll.failed("server", 503), poll.failed("server", 503), poll.failed("server", 503)] == [DROP, DROP, ALERT]
    assert not poll.stopped


def test_a_success_between_failures_resets_the_count():
    from mapflow_next.core.failures import DROP, PollFailures
    poll = PollFailures(3)
    results = [poll.failed("server"), poll.failed("server")]
    poll.succeeded()
    results += [poll.failed("server"), poll.failed("server")]
    assert results == [DROP] * 4


def test_a_permanent_poll_failure_stops_until_a_success():
    from mapflow_next.core.failures import STOP, PollFailures
    poll = PollFailures(3)
    assert poll.failed("forbidden", 403) == STOP and poll.stopped
    poll.succeeded()
    assert not poll.stopped
    assert poll.failed("client", 400) == STOP and poll.stopped
    # A bug in a callback repeats on every tick: stop, and the guard's line is the user's notice
    poll.succeeded()
    assert poll.failed("plugin", 200) == STOP and poll.stopped


def test_auth_is_not_counted_as_a_poll_failure():
    from mapflow_next.core.failures import ALERT, DROP, PollFailures
    poll = PollFailures(3)
    assert [poll.failed("server"), poll.failed("server"), poll.failed("auth", 401), poll.failed("server")] == \
        [DROP, DROP, DROP, ALERT]


def test_poll_notice_names_what_stopped_and_why():
    from mapflow_next.core.failures import ALERT, DROP, STOP, poll_notice
    assert poll_notice(DROP, "account status", "x") == ""
    assert poll_notice(STOP, "account status", "x", "plugin") == ""
    alert = poll_notice(ALERT, "processings list", "Mapflow is down.", "server")
    assert "processings list" in alert and "Mapflow is down." in alert
    stop = poll_notice(STOP, "account status", "Not available for your account.", "forbidden")
    assert "account status" in stop and "Not available for your account." in stop


def test_an_empty_list_text_comes_only_after_a_successful_answer():
    from mapflow_next.core.failures import empty_list_text
    none = "No processings in this project yet."
    assert empty_list_text("processings", none, loaded=False, loading=False, failed=False) == "Loading processings…"
    assert empty_list_text("processings", none, loaded=False, loading=True, failed=False) == "Loading processings…"
    assert empty_list_text("processings", none, loaded=False, loading=False, failed=True) == \
        "Processings didn't load."
    assert empty_list_text("processings", none, loaded=True, loading=True, failed=False) == "Loading processings…"
    assert empty_list_text("processings", none, loaded=True, loading=False, failed=False) == none


def test_project_gone_text_says_what_opened():
    from mapflow_next.core.failures import project_gone_text
    assert "Roads" in project_gone_text("Roads", True) and "Home is open" in project_gone_text("Roads", True)
    assert "no other project" in project_gone_text("Roads", False)
    assert project_gone_text("", True).startswith("The project")


def test_project_deleted_text_names_the_project_and_what_opened():
    from mapflow_next.core.failures import project_deleted_text
    assert project_deleted_text("Roads", True) == "Project “Roads” is deleted. Home is open instead."
    assert "no other project to open" in project_deleted_text("Roads", False)
    assert project_deleted_text("Roads", None) == "Project “Roads” is deleted."
    assert project_deleted_text("", True).startswith("The project")


def test_core_imports_no_qt():
    """`core/` is the one package every layer may import (spec/007 layer rules), and it is pure Python."""
    import ast
    problems = []
    for path in sorted((PLUGIN / "core").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else [])
            problems += [f"{path.name}:{node.lineno}: imports {name}" for name in names
                         if name.split(".")[0] in ("qgis", "PyQt5", "PyQt6", "sip")]
    assert not problems, "\n".join(problems)


# ---------- the source check: every entry point Qt calls is guarded ----------

# Qt C++ slots: nothing of the plugin runs, so there is nothing to guard. A new entry needs a comment.
QT_SLOTS = {
    "setChecked",      # plugin.py: the dock's visibility moves the toolbar button
    "reject",          # ui/settings_dialog.py: a button closes its own dialog
}


def _is_guarded_decorator(node):
    import ast
    if isinstance(node, ast.Call):              # @guarded(default=False)
        node = node.func
    return (isinstance(node, ast.Name) and node.id == "guarded") or \
        (isinstance(node, ast.Attribute) and node.attr == "guarded")


def _is_guarded_def(node):
    return any(_is_guarded_decorator(decorator) for decorator in node.decorator_list)


def _entry_point(call):
    """The callable that Qt will run for `x.connect(f)` or `QTimer.singleShot(ms, f)`, or None."""
    import ast
    func = call.func
    if not isinstance(func, ast.Attribute):
        return None
    if func.attr == "connect" and call.args:
        return call.args[0]
    if func.attr == "singleShot" and len(call.args) >= 2:
        return call.args[1]
    return None


def rule_entry_points(source):
    """Every callable that Qt runs is guarded: `guarded(...)` at the connection site, a `self.method` that is
    decorated with `@guarded` in the same class, a local function decorated with it, a `partial` of those,
    or `signal.emit` (nothing of the plugin runs there; the receiving slots are guarded themselves)."""
    import ast
    tree = ast.parse(source)
    problems = []

    def defs(scope, name):
        return [n for n in ast.iter_child_nodes(scope) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                and n.name == name]

    def fine(arg, stack):
        if isinstance(arg, ast.Call):
            func = arg.func
            if isinstance(func, ast.Name) and func.id == "guarded" or \
                    isinstance(func, ast.Attribute) and func.attr == "guarded":
                return True
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            return name == "partial" and bool(arg.args) and fine(arg.args[0], stack)
        if isinstance(arg, ast.Attribute):
            if arg.attr == "emit":
                return True
            if isinstance(arg.value, ast.Name) and arg.value.id == "self":
                classes = [s for s in stack if isinstance(s, ast.ClassDef)]
                found = defs(classes[-1], arg.attr) if classes else []
                if found:
                    return all(_is_guarded_def(n) for n in found)
            return arg.attr in QT_SLOTS
        if isinstance(arg, ast.Name):
            for scope in reversed(stack):
                if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    found = defs(scope, arg.id)
                    if found:
                        return all(_is_guarded_def(n) for n in found)
        return False

    def visit(node, stack):
        if isinstance(node, ast.Call):
            arg = _entry_point(node)
            if arg is not None and not fine(arg, stack):
                problems.append((node.lineno, f"`{ast.unparse(arg)[:60]}` is an entry point that is not guarded: "
                                              "decorate the method with @guarded, or wrap it: guarded(...)"))
        scoped = isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        for child in ast.iter_child_nodes(node):
            visit(child, stack + [node] if scoped else stack)

    visit(tree, [])
    return problems


def _src(text):
    import textwrap
    return textwrap.dedent(text).lstrip("\n")


def test_every_entry_point_is_guarded():
    _bites(rule_entry_points, "button.clicked.connect(lambda: run())\n",
           "button.clicked.connect(guarded(lambda: run()))\n")
    _bites(rule_entry_points, "QTimer.singleShot(0, lambda: run())\n",
           "QTimer.singleShot(0, guarded(lambda: run()))\n")
    _bites(rule_entry_points, "dock.visibilityChanged.connect(session.set_active)\n",
           "dock.visibilityChanged.connect(self.action.setChecked)\n")
    _bites(rule_entry_points, "a.changed.connect(b.run)\n", "a.changed.connect(b.changed.emit)\n")
    _bites(rule_entry_points, _src("""
        class A:
            def go(self): pass
            def f(self):
                b.clicked.connect(self.go)
        """), _src("""
        class A:
            @guarded
            def go(self): pass
            def f(self):
                b.clicked.connect(self.go)
        """))
    _bites(rule_entry_points, _src("""
        class A:
            def f(self):
                b.clicked.connect(self.missing)
        """), _src("""
        class A:
            def f(self):
                b.clicked.connect(guarded(self.missing))
        """))
    _bites(rule_entry_points, _src("""
        class A:
            def go(self, key): pass
            def f(self):
                s.connect(partial(self.go, 1))
        """), _src("""
        class A:
            @guarded
            def go(self, key): pass
            def f(self):
                s.connect(partial(self.go, 1))
        """))
    _bites(rule_entry_points, _src("""
        def f():
            def apply(): pass
            s.connect(apply)
        """), _src("""
        def f():
            @guarded
            def apply(): pass
            s.connect(apply)
        """))
    # the same method name in two classes: each class is judged by its own def
    _bites(rule_entry_points, _src("""
        class A:
            @guarded
            def go(self): pass
        class B:
            def go(self): pass
            def f(self):
                s.connect(self.go)
        """), _src("""
        class A:
            def go(self): pass
        class B:
            @guarded
            def go(self): pass
            def f(self):
                s.connect(self.go)
        """))
    problems = _tree_problems_of(rule_entry_points)
    assert not problems, "\n".join(problems)


# Qt calls these methods of a class of the plugin: a `*Event` handler, `event`, an event filter,
# the size methods (`sizeHint`, `minimumSizeHint`, `hasHeightForWidth`, `heightForWidth`), `QgsTask.finished` and
# `QgsMapTool.deactivate`. An exception that leaves one opens the raw error dialog of QGIS, as one that leaves a
# slot.
QT_VIRTUALS = re.compile(r"^(?:[a-z][A-Za-z]*Event|event|eventFilter|finished|deactivate|heightForWidth|"
                         r"hasHeightForWidth|sizeHint|minimumSizeHint)$")
# `cancel` is called by Qt on a `QgsTask` only: another class may have a `cancel` that Qt never calls.
QT_TASK_VIRTUALS = {"cancel"}


def _has_base(cls, name):
    import ast
    for base in cls.bases:
        if (isinstance(base, ast.Name) and base.id == name) or \
                (isinstance(base, ast.Attribute) and base.attr == name):
            return True
    return False


def _own_returns(node):
    """The `return` statements of a method's own body: not those of a nested function or lambda."""
    import ast
    found, stack = [], list(node.body)
    while stack:
        item = stack.pop()
        if isinstance(item, ast.Return):
            found.append(item)
        if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(item))
    return found


def _has_result(node):
    """The method gives Qt a value: a return annotation other than `None`, or a `return <value>`."""
    import ast
    if node.returns is not None and not (isinstance(node.returns, ast.Constant) and node.returns.value is None):
        return True
    return any(r.value is not None and not (isinstance(r.value, ast.Constant) and r.value.value is None)
               for r in _own_returns(node))


def _has_default(node):
    """The method has the decorator `guarded(default=...)`."""
    import ast
    return any(isinstance(d, ast.Call) and _is_guarded_decorator(d) and any(k.arg == "default" for k in d.keywords)
               for d in node.decorator_list)


def _default_of(node):
    """The expression of the `default=` of the decorator `guarded(default=...)`, or None."""
    import ast
    for d in node.decorator_list:
        if isinstance(d, ast.Call) and _is_guarded_decorator(d):
            for k in d.keywords:
                if k.arg == "default":
                    return k.value
    return None


def _is_qsize_call(expr):
    import ast
    return isinstance(expr, ast.Call) and (
        (isinstance(expr.func, ast.Name) and expr.func.id == "QSize")
        or (isinstance(expr.func, ast.Attribute) and expr.func.attr == "QSize"))


def rule_virtual_overrides(source):
    """Every method that Qt calls by name (see QT_VIRTUALS) is decorated with `@guarded`, and one that gives Qt
    a value is decorated with `@guarded(default=...)`: PyQt raises a `TypeError` for a `None` where Qt wants a
    `bool` or an `int`."""
    import ast
    problems = []
    for cls in ast.walk(ast.parse(source)):
        if not isinstance(cls, ast.ClassDef):
            continue
        for node in cls.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not (QT_VIRTUALS.match(node.name) or (node.name in QT_TASK_VIRTUALS and _has_base(cls, "QgsTask"))):
                continue
            where = f"`{cls.name}.{node.name}` is a Qt virtual method"
            if not _is_guarded_def(node):
                problems.append((node.lineno, f"{where} that is not guarded: decorate it with @guarded"))
            elif _has_result(node) and not _has_default(node):
                problems.append((node.lineno, f"{where} with a result that is guarded without a default: "
                                              "decorate it with @guarded(default=...)"))
            elif node.name in ("sizeHint", "minimumSizeHint") and not _is_qsize_call(_default_of(node)):
                problems.append((node.lineno, f"{where} whose default is not a QSize: PyQt raises a `TypeError` "
                                              "for another value, so use @guarded(default=QSize(-1, -1))"))
    return problems


def test_every_qt_virtual_override_is_guarded():
    _bites(rule_virtual_overrides, _src("""
        class A(QgsMapTool):
            def canvasReleaseEvent(self, event): pass
        """), _src("""
        class A(QgsMapTool):
            @guarded
            def canvasReleaseEvent(self, event): pass
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(QObject):
            def eventFilter(self, obj, event): return False
        """), _src("""
        class A(QObject):
            @guarded(default=False)
            def eventFilter(self, obj, event): return False
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(QObject):
            @guarded
            def eventFilter(self, obj, event): return False
        """), _src("""
        class A(QObject):
            @guarded(default=False)
            def eventFilter(self, obj, event) -> bool: return False
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(QWidget):
            def event(self, event): return super().event(event)
        """), _src("""
        class A(QWidget):
            @guarded(default=False)
            def event(self, event) -> bool: return super().event(event)
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(QWidget):
            @guarded
            def event(self, event) -> bool: return super().event(event)
        """), _src("""
        class A(QWidget):
            @guarded(default=False)
            def event(self, event) -> bool: return super().event(event)
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(QWidget):
            @guarded
            def heightForWidth(self, width) -> int: return 1
        """), _src("""
        class A(QWidget):
            @guarded(default=-1)
            def heightForWidth(self, width) -> int: return 1
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(QWidget):
            def heightForWidth(self, width): return 1
        """), _src("""
        class A(QWidget):
            @guarded(default=-1)
            def heightForWidth(self, width): return 1
        """))
    # a size method gives Qt a QSize (or a bool): its default is a QSize (or False), not None
    _bites(rule_virtual_overrides, _src("""
        class A(QWidget):
            @guarded
            def sizeHint(self) -> QSize: return QSize(1, 1)
        """), _src("""
        class A(QWidget):
            @guarded(default=QSize(-1, -1))
            def sizeHint(self) -> QSize: return QSize(1, 1)
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(QWidget):
            @guarded(default=None)
            def sizeHint(self) -> QSize: return QSize(1, 1)
        """), _src("""
        class A(QWidget):
            @guarded(default=QSize(-1, -1))
            def sizeHint(self) -> QSize: return QSize(1, 1)
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(QWidget):
            def minimumSizeHint(self): return QSize(1, 1)
        """), _src("""
        class A(QWidget):
            @guarded(default=QSize(-1, -1))
            def minimumSizeHint(self): return QSize(1, 1)
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(QWidget):
            def hasHeightForWidth(self) -> bool: return True
        """), _src("""
        class A(QWidget):
            @guarded(default=False)
            def hasHeightForWidth(self) -> bool: return True
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(QgsTask):
            def finished(self, ok): pass
        """), _src("""
        class A(QgsTask):
            @guarded
            def finished(self, ok): pass
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(QgsTask):
            def cancel(self): pass
        """), _src("""
        class A(QgsTask):
            @guarded
            def cancel(self) -> None: pass
        """))
    _bites(rule_virtual_overrides, _src("""
        class A(core.QgsTask):
            def cancel(self): pass
        """), _src("""
        class A(core.QgsTask):
            @guarded
            def cancel(self): pass
        """))
    # a `cancel` of a class that is not a task is not Qt's; a void handler keeps the bare decorator
    assert not rule_virtual_overrides("class A:\n    def cancel(self): pass\n")
    assert not rule_virtual_overrides(_src("""
        class A(QWidget):
            @guarded
            def paintEvent(self, event) -> None:
                def inner(): return 1
                super().paintEvent(event)
        """))
    _bites(rule_virtual_overrides, "class A:\n    def deactivate(self): pass\n",
           "class A:\n    @guarded\n    def deactivate(self): pass\n")
    # a method of another name, and a function outside a class, are not Qt's
    assert not rule_virtual_overrides("class A:\n    def paint(self): pass\ndef keyPressEvent(e): pass\n")
    problems = _tree_problems_of(rule_virtual_overrides)
    assert not problems, "\n".join(problems)


def _tree_problems_of(rule):
    problems = []
    for path in sorted(PLUGIN.rglob("*.py")):
        name = str(path.relative_to(PLUGIN))
        problems += [f"{name}:{number}: {why}" for number, why in rule(path.read_text(encoding="utf-8"))]
    return problems


# ---------- core/origin.py: which requests may carry Mapflow credentials ----------

def _origin(url):
    from urllib.parse import urlsplit
    from mapflow_next.core.origin import Origin
    parts = urlsplit(url)
    return Origin.from_parts(parts.scheme, parts.hostname or "", parts.port if parts.port else -1)


def _carries(request, api):
    from mapflow_next.core.origin import carries_credentials
    return carries_credentials(_origin(request), _origin(api))


def test_origin_same_scheme_host_and_port_carries():
    assert _carries("https://api.example/rest/x", "https://api.example/rest")
    assert _carries("https://API.Example./a", "https://api.example/rest")


def test_origin_default_port_written_out_is_the_same_origin():
    assert _carries("https://api.example:443/x", "https://api.example")
    assert _carries("https://api.example/x", "https://api.example:443")
    assert _carries("http://127.0.0.1:80/x", "http://127.0.0.1")


def test_origin_another_port_host_or_scheme_does_not_carry():
    assert not _carries("https://api.example:8443/x", "https://api.example")
    assert not _carries("https://cdn.example/x", "https://api.example")
    assert not _carries("https://api.example.evil.example/x", "https://api.example")
    assert not _carries("http://api.example/x", "https://api.example")
    assert not _carries("http://127.0.0.1:9000/x", "http://127.0.0.1:8000")


def test_origin_of_a_relative_or_empty_url_is_none_and_never_carries():
    from mapflow_next.core.origin import Origin, carries_credentials
    assert Origin.from_parts("", "", -1) is None
    assert Origin.from_parts("https", "", -1) is None
    assert Origin.from_parts("", "api.example", -1) is None
    api = _origin("https://api.example")
    assert not carries_credentials(None, api)
    assert not carries_credentials(api, None)
    assert not carries_credentials(None, None)


def test_origin_plain_http_carries_only_on_a_local_host():
    assert not _carries("http://api.example/x", "http://api.example")
    assert not _carries("http://192.168.1.5:8000/x", "http://192.168.1.5:8000")
    assert _carries("http://127.0.0.1:8000/x", "http://127.0.0.1:8000")
    assert _carries("http://localhost:8000/x", "http://localhost:8000")
    assert _carries("http://[::1]:8000/x", "http://[::1]:8000")
    assert _carries("http://127.0.0.2:8000/x", "http://127.0.0.2:8000")


def test_origin_is_local_names():
    from mapflow_next.core.origin import is_local
    assert is_local("localhost") and is_local("LOCALHOST") and is_local("127.0.0.1") and is_local("::1")
    assert not is_local("localhost.evil.example") and not is_local("api.example") and not is_local("")
    assert not is_local("10.0.0.1")


HOSTILE_IDS = ["../../etc/passwd", "../escape", "a/b/c", "a\\b", "..", "/abs", "", "x" * 5000, "id\x00x", "\ud800"]


@pytest.mark.parametrize("image_id", HOSTILE_IDS)
def test_safe_stem_cannot_leave_the_folder(image_id, tmp_path):
    import re
    from mapflow_next.core.filenames import safe_stem
    stem = safe_stem(image_id)
    assert re.fullmatch(r"preview_[0-9a-f]{16}", stem)
    for suffix in (".png", ".jpg", ".vrt", ".tif", ".pgw"):
        assert (tmp_path / (stem + suffix)).resolve().parent == tmp_path.resolve()
        assert Path(stem + suffix).name == stem + suffix


def test_safe_stem_never_carries_the_id():
    from mapflow_next.core.filenames import safe_stem
    uuid = "6f1c2a3e-8b4d-4c5e-9f10-a1b2c3d4e5f6"
    assert uuid not in safe_stem(uuid) and "6f1c2a3e" not in safe_stem(uuid)


def test_safe_stem_is_stable_and_tells_ids_apart():
    from mapflow_next.core.filenames import safe_stem
    assert safe_stem("img-1") == safe_stem("img-1")
    assert safe_stem("a/b") != safe_stem("a_b")
    assert safe_stem("img-1") != safe_stem("img-1_0")


def test_preview_files_have_no_system_temp_folder_of_their_own():
    root = Path(__file__).resolve().parent.parent / "mapflow_next"
    assert "gettempdir" not in (root / "qgis_bridge" / "layers.py").read_text(encoding="utf-8")
    assert "gettempdir" not in (root / "plugin.py").read_text(encoding="utf-8")


# ---------- core/report.py: the text of a report (spec/006 § The report dialog) ----------

REMOVED = "[removed]"


def _environment():
    from mapflow_next.core.report import Environment
    return Environment(plugin_version="4.0.0", qgis_version="3.28.15", qt_version="5.15.3",
                       os="Linux-6.8-x86_64", env="staging", domain="mapflow.ai")


@pytest.mark.parametrize("text, secret", [
    ("Authorization: Bearer abc123", "abc123"),
    ("authorization: Token zzz999", "zzz999"),
    ("AUTHORIZATION:xyz789", "xyz789"),
    ("sent Bearer eyfake-value now", "eyfake-value"),
    ("sent Basic dXNlcjpwYXNz now", "dXNlcjpwYXNz"),
    ('{"access_token": "AAA111", "ok": 1}', "AAA111"),
    ('{"refresh_token":"RRR222"}', "RRR222"),
    ("{'id_token': 'III333', 'x': 1}", "III333"),
    ('{"password": "pa ss 444"}', "pa ss 444"),  # pragma: allowlist secret
    ('{"client_secret": "SSS555"}', "SSS555"),  # pragma: allowlist secret
    ('{"api_key": "KKK666"}', "KKK666"),  # pragma: allowlist secret
    ("grant_type=password&password=PPP777&username=me", "PPP777"),
    ("token=TTT888 and more", "TTT888"),
    ("code=CCC999&state=s", "CCC999"),
    ('{"access_token": "CUT000', "CUT000"),                       # a body that was cut inside the value
    ("{'refresh_token': 'CUT111", "CUT111"),
    ("seen eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl here", "eyJhbGciOiJIUzI1NiJ9"),  # pragma: allowlist secret
    ("cut eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOi", "eyJzdWIiOi"),
])
def test_redact_removes_each_kind_of_secret(text, secret):
    from mapflow_next.core.report import redact
    assert secret in text
    out = redact(text)
    assert secret not in out and REMOVED in out


@pytest.mark.parametrize("text, secret, kept", [
    ("GET https://s3.example.com/a/b.tif?X-Amz-Signature=SIG123&X-Amz-Date=D", "SIG123",
     "https://s3.example.com/a/b.tif"),
    ("GET https://s3.example.com/a/b.tif?plain=Q42", "Q42", "https://s3.example.com/a/b.tif"),
    ("redirect https://app.example.com/cb#access_token=FRAG5", "FRAG5", "https://app.example.com/cb"),
])
def test_redact_cuts_the_query_and_fragment_of_a_url(text, secret, kept):
    from mapflow_next.core.report import redact
    out = redact(text)
    assert secret not in out and kept in out and "?" not in out and "#" not in out


def test_redact_keeps_the_words_around_a_secret():
    from mapflow_next.core.report import redact
    out = redact('{"access_token": "AAA", "name": "Roads", "count": 3} for https://h.io/p/q?x=1 failed')
    assert '"name": "Roads"' in out and '"count": 3' in out and out.endswith("https://h.io/p/q failed")
    assert redact("Authorization: Bearer abc\nnext line stays").endswith("next line stays")
    assert "Authorization:" not in redact("Authorization: Bearer abc")
    assert redact("Processing failed: area is too large (status 422)") == \
        "Processing failed: area is too large (status 422)"


def test_redact_keeps_an_api_error_code():
    from mapflow_next.core.report import redact
    body = '{"code": "processing.blocksNotAvailable", "message": "No blocks"}'
    assert redact(body) == body


def test_redact_removes_the_literals_it_is_given():
    from mapflow_next.core.report import redact
    out = redact("the session held AbCdEf-literal-token in a place no pattern knows",
                 secrets=("AbCdEf-literal-token", ""))
    assert "AbCdEf" not in out and out.startswith("the session held") and REMOVED in out
    assert redact("no change", secrets=("",)) == "no change"


def test_redact_twice_is_the_same_as_once():
    from mapflow_next.core.report import redact
    once = redact('Authorization: Bearer A\n{"password": "B"} https://h.io/p?q=1 eyJabcdefghijk.l.m')
    assert redact(once) == once


def test_without_query_cuts_at_the_question_mark():
    from mapflow_next.core.report import without_query
    assert without_query("https://h.io/a/b?x=1&y=2") == "https://h.io/a/b"
    assert without_query("https://h.io/a/b") == "https://h.io/a/b"


def test_summary_is_one_short_line_without_secrets():
    from mapflow_next.core.report import summary_of
    text = summary_of(ValueError("line one\nline two  with   gaps"))
    assert text == "ValueError: line one line two with gaps"
    assert "\n" not in summary_of(ValueError("a\r\nb"))
    long = summary_of(ValueError("x" * 1000))
    assert len(long) <= 201 and long.endswith("…")
    out = summary_of(ValueError("bad header Authorization: Bearer BBB"))
    assert "BBB" not in out and out.startswith("ValueError: bad header")


def test_summary_from_strings_is_the_summary_of_the_exception():
    from mapflow_next.core.report import summary_from, summary_of
    exc = ValueError("a\nb  Authorization: Bearer BBB")
    assert summary_from("ValueError", str(exc)) == summary_of(exc)
    assert "TOKEN" not in summary_from("KeyError", "has TOKEN inside", ["TOKEN"])


def _failed_request():
    from mapflow_next.core.report import RequestInfo
    body = ('{"access_token": "AAA", "refresh_token": "RRR", '
            '"password": "PPP", "rest": "kept-text"}')  # pragma: allowlist secret
    return RequestInfo("GET", "https://api.example.com/rest/user/status?X-Amz-Signature=SECRET&token=T", 200, body)


def test_a_request_report_has_the_request_and_no_secret():
    from mapflow_next.core.report import summary_of, technical_text
    try:
        raise ValueError("callback broke on Authorization: Bearer BBB")
    except ValueError as exc:
        details = "GET https://api.example.com/rest/user/status: on_success\n" + "".join(
            __import__("traceback").format_exception(type(exc), exc, exc.__traceback__))
        text = technical_text(summary_of(exc), details, _failed_request(), _environment())
    for secret in ("SECRET", "AAA", "RRR", "PPP", "BBB"):
        assert secret not in text, secret
    assert "token=T" not in text and "?" not in text.split("Response body:")[0].split("Request:")[1].split("\n")[0]
    assert "Authorization:" not in text
    assert "Request: GET https://api.example.com/rest/user/status\n" in text
    assert "HTTP status: 200" in text
    assert "Response body:" in text and "kept-text" in text
    assert "ValueError" in text and "Traceback" in text


def test_a_report_without_a_request_has_no_request_lines():
    from mapflow_next.core.report import technical_text
    text = technical_text("ZeroDivisionError: division by zero", "Page.slot\nTraceback ...", None, _environment())
    assert "Request:" not in text and "HTTP status" not in text and "Response body" not in text
    assert text.startswith("ZeroDivisionError: division by zero")
    assert "Traceback" in text


def test_a_report_names_the_plugin_qgis_qt_os_and_environment():
    from mapflow_next.core.report import technical_text
    text = technical_text("E: x", "", None, _environment())
    for part in ("4.0.0", "3.28.15", "5.15.3", "Linux-6.8-x86_64", "staging"):
        assert part in text, part


def test_the_response_body_is_redacted_before_it_is_cut():
    from mapflow_next.core.report import RequestInfo, technical_text
    body = "x" * 1990 + ' "access_token": "TOKENTOKENTOKEN" ' + "y" * 500
    text = technical_text("E: x", "", RequestInfo("POST", "https://h.io/a", 500, body), _environment())
    assert "TOKENTOKEN" not in text and "TOKEN" not in text.replace("access_token", "")
    shown = text.split("Response body:\n")[1]
    assert "[cut]" in shown and len(shown.split("[cut]")[0]) <= 2100
    short = technical_text("E: x", "", RequestInfo("POST", "https://h.io/a", 500, "short body"), _environment())
    assert "short body" in short and "[cut]" not in short


def test_the_literal_secrets_of_the_session_are_removed_from_a_report():
    from mapflow_next.core.report import RequestInfo, technical_text
    text = technical_text("E: x", "trace with SESSIONVALUE in it",
                          RequestInfo("GET", "https://h.io/a", 200, "body SESSIONVALUE"), _environment(),
                          secrets=("SESSIONVALUE",))
    assert "SESSIONVALUE" not in text


def test_the_comment_goes_above_the_technical_part():
    from mapflow_next.core.report import compose
    out = compose("  I pressed Run twice.  \n", "ValueError: x\nTraceback")
    assert out == "I pressed Run twice.\n\nValueError: x\nTraceback"
    assert compose("", "ValueError: x") == "ValueError: x"
    assert compose("  \n ", "ValueError: x") == "ValueError: x"


def test_mailto_carries_the_address_a_one_line_subject_and_the_body():
    from urllib.parse import parse_qs, unquote, urlsplit
    from mapflow_next.core.report import mailto
    body = "Comment & more #1 100% a+b ünï ☃\n\nLine 2\nLine 3"
    link = mailto("help@example.io", "Mapflow Next 4.0.0: E\nsecond line", body)
    assert link.startswith("mailto:help@example.io?subject=")
    parts = urlsplit(link)
    assert parts.scheme == "mailto" and unquote(parts.path) == "help@example.io"
    query = parse_qs(parts.query, keep_blank_values=True)
    assert set(query) == {"subject", "body"}
    assert query["subject"] == ["Mapflow Next 4.0.0: E second line"]
    assert query["body"] == [body.replace("\n", "\r\n")]
    encoded = link.split("?", 1)[1]
    assert "\n" not in link and " " not in link and "#" not in link and encoded.count("&") == 1


def test_the_mailto_subject_is_cut():
    from urllib.parse import parse_qs, urlsplit
    from mapflow_next.core.report import mailto
    subject = parse_qs(urlsplit(mailto("a@b.io", "S" * 500, "b")).query)["subject"][0]
    assert len(subject) <= 100


def test_the_guard_passes_the_request_to_the_reporter(reporter):
    from mapflow_next.core import guard
    from mapflow_next.core.report import RequestInfo
    request = RequestInfo("GET", "https://h.io/a", 200, "ok")
    guard.report(ValueError("x"), "where", request)
    guard.report(ValueError("y"), "elsewhere")
    assert reporter[0][2] is request and reporter[1][2] is None
    assert reporter[0][1].startswith("where\n")


def rule_report_dialog_is_opened_only_by_the_plugin(source):
    import ast
    problems = []
    for node in ast.walk(ast.parse(source)):
        names = ([alias.name for alias in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else [])
        names += [node.id] if isinstance(node, ast.Name) else [node.attr] if isinstance(node, ast.Attribute) else []
        names += [node.module or ""] if isinstance(node, ast.ImportFrom) else []
        if any(name == "ReportDialog" or name.endswith(".report_dialog") or name == "report_dialog"
               for name in names):
            problems.append((node.lineno, "only plugin.py opens the report dialog: it is the user's button"))
    return sorted(set(problems))


def test_only_the_report_button_opens_the_report_dialog():
    _bites(rule_report_dialog_is_opened_only_by_the_plugin,
           "from .ui.report_dialog import ReportDialog\n", "from .ui.dock import MapflowDock\n")
    _bites(rule_report_dialog_is_opened_only_by_the_plugin,
           "dialog = ReportDialog(a, b)\n", "dialog = RenameDialog()\n")
    _bites(rule_report_dialog_is_opened_only_by_the_plugin,
           "from .ui import report_dialog\n", "from .ui import rename_dialog\n")
    problems = []
    for path in sorted(PLUGIN.rglob("*.py")):
        name = str(path.relative_to(PLUGIN))
        if name in ("plugin.py", "ui/report_dialog.py"):
            continue
        problems += [f"{name}:{number}: {why}" for number, why in
                     rule_report_dialog_is_opened_only_by_the_plugin(path.read_text(encoding="utf-8"))]
    assert not problems, "\n".join(problems)
    assert "ReportDialog" in (PLUGIN / "plugin.py").read_text(encoding="utf-8")


# ---------- download an original image (spec/002_C § GET /rasters/image/{image_id}/download) ----------

@pytest.mark.parametrize("data, expected", [
    ({"id": "i"}, True),                                       # the field is absent: downloadable
    ({"id": "i", "available_for_download": None}, True),       # null counts as absent
    ({"id": "i", "available_for_download": True}, True),
    ({"id": "i", "available_for_download": False}, False),
])
def test_image_is_downloadable_unless_the_api_says_not(data, expected):
    from mapflow_next.core.models import MosaicImage
    assert MosaicImage.from_api(data).available_for_download is expected


def test_image_download_link_from_the_answer():
    from mapflow_next.core.models import ImageDownload
    link = ImageDownload.from_api({"download_url": "https://s3.example/a?sig=1", "filename": "a.tif",
                                   "expires_in": 3600})
    assert (link.url, link.filename, link.expires_in) == ("https://s3.example/a?sig=1", "a.tif", 3600)
    empty = ImageDownload.from_api({})
    assert (empty.url, empty.filename, empty.expires_in) == ("", "", 0)
    assert ImageDownload.from_api({"download_url": None, "filename": None, "expires_in": None}).url == ""


@pytest.mark.parametrize("name, expected", [
    ("beirut_0.5m.tif", "beirut_0.5m.tif"),
    ("../../etc/passwd", "passwd"),
    ("C:\\Users\\me\\scene.tif", "scene.tif"),
    ("dir/sub\\scene.tif", "scene.tif"),
    ("a\x00b\x1f.tif", "ab.tif"),
    ('we<ir>d:"na|me?*.tif', "weirdname.tif"),
    ("  ..scene.tif.. ", "scene.tif"),
    ("..", "image.tif"),
    ("", "image.tif"),
    ("dir/", "image.tif"),
    ("   ", "image.tif"),
])
def test_safe_filename_keeps_only_a_plain_name(name, expected):
    from mapflow_next.core.filenames import safe_filename
    assert safe_filename(name, "image.tif") == expected


def test_safe_filename_cleans_its_fallback_too_and_never_returns_empty():
    from mapflow_next.core.filenames import safe_filename
    assert safe_filename("", "../other.tif") == "other.tif"
    assert safe_filename("..", "") == "download"
    assert safe_filename(None, None) == "download"


@pytest.mark.parametrize("step, status, expected", [
    ("link", 403, "This image can't be downloaded."),
    ("link", 404, "The image wasn't found. It may have been deleted."),
    ("link", 409, "The image isn't ready for download yet. Try again later."),
    ("file", 403, "The download link was refused or has expired. Try again."),
    ("file", 404, "The download link was refused or has expired. Try again."),
    ("file", 409, "the fallback"),
    ("link", 500, "the fallback"),
    ("link", None, "the fallback"),
    ("file", None, "the fallback"),
])
def test_image_download_failure_texts(step, status, expected):
    from mapflow_next.core.messages import image_download_failure
    assert image_download_failure(step, status, "the fallback") == expected


@pytest.mark.parametrize("expected, blocks", [
    ("5.0.0", True),
    ("5.0.0-beta", True),
    ("10.0.0", True),
    (" 5.0.0\n", True),
    ("4.1.0", False),
    ("4.0.1", False),
    ("4.0.0", False),
    ("3.9.0", False),
    ("4.0.0-beta", False),
    ("", False),
    ("   ", False),
    (None, False),
    ("not a version", False),
    ("5", False),
    ("5.0", False),
    ("v5.0.0", False),
    ("<html>5.0.0</html>", False),
    ('{"version": "5.0.0"}', False),
])
def test_a_higher_major_version_blocks_the_plugin(expected, blocks):
    from mapflow_next.core.versions import requires_upgrade
    assert requires_upgrade("4.0.0", expected) is blocks


@pytest.mark.parametrize("own", ["", "dev", "4", None])
def test_a_plugin_version_that_is_not_a_version_is_never_blocked(own):
    from mapflow_next.core.versions import requires_upgrade
    assert requires_upgrade(own, "5.0.0") is False


def test_parse_version_reads_three_numbers_and_ignores_a_suffix():
    from mapflow_next.core.versions import parse_version
    assert parse_version("4.0.0-beta") == (4, 0, 0)
    assert parse_version("4.0.0+build.7") == (4, 0, 0)
    assert parse_version(" 12.3.45\n") == (12, 3, 45)
    assert parse_version("x") is None
    assert parse_version("") is None
    assert parse_version(None) is None


def test_format_version_gives_the_clean_text_or_empty():
    from mapflow_next.core.versions import format_version
    assert format_version(" 5.0.0-beta\n") == "5.0.0-beta"
    assert format_version("5.0.0+b1") == "5.0.0+b1"
    assert format_version("<html>5.0.0</html>") == ""
    assert format_version(None) == ""


# ---------- a QGIS tile layer as the imagery (spec/002_B § Imagery from a QGIS tile layer) ----------

def _source(url="https://tiles.example.com/{z}/{x}/{y}.png", **parts):
    from mapflow_next.core.tile_layers import TileSource
    return TileSource(url=url, **parts)


def test_a_tile_source_is_read_from_the_decoded_parts():
    from mapflow_next.core.tile_layers import UNREADABLE, tile_source
    parts = {"type": "xyz", "url": "https://t.example.com/{z}/{x}/{y}.png?key=a&b=c", "zmin": "2", "zmax": "17",
             "username": "us&er", "password": "p@ss",  # pragma: allowlist secret
             "authcfg": "abc1234", "referer": "https://r.example.com",
             "http-header:X-Key": "abc", "HTTP-Header:Accept": "x"}
    source = tile_source(parts, lambda config_id: "Basic" if config_id == "abc1234" else "")
    assert source.url == "https://t.example.com/{z}/{x}/{y}.png?key=a&b=c"
    assert (source.zmin, source.zmax) == (2, 17)
    assert (source.login, source.password) == ("us&er", "p@ss")  # pragma: allowlist secret
    assert source.auth_method == "Basic" and source.referer and source.headers == ("X-Key", "Accept")
    # an id that QGIS does not know is a configuration the plugin cannot read
    assert tile_source(parts, lambda _id: "").auth_method == UNREADABLE
    # no zoom range, no login, no configuration
    plain = tile_source({"type": "xyz", "url": "https://t.example.com/{z}/{x}/{y}.png"})
    assert (plain.zmin, plain.zmax, plain.login, plain.auth_method, plain.referer, plain.headers) == \
        (None, None, "", "", False, ())
    # not an XYZ source: WMS, WMTS, a file
    assert tile_source({"url": "https://x/wms", "layers": "a", "styles": "", "format": "image/png"}) is None
    assert tile_source({"contextualWMSLegend": "0", "crs": "EPSG:3857", "url": "https://x/wmts"}) is None
    assert tile_source({}) is None


# What QGIS wrote for one connection (a TMS address with a literal %2F and %25, `+`, `#` and a non-ASCII letter in
# it, a login with `+`, `&`, `#`, a space and a non-ASCII letter), and the parts QGIS read back with
# `QgsProviderRegistry.decodeUri("wms", source)`: tests/e2e_flow.py `check_tile_source_from_qgis` makes both on
# QGIS 3.28.15 and QGIS 4.2.3. The two versions write different texts and read the same address.
QGIS_WROTE = {
    "QGIS 3.28": ("type=xyz&url=https://t.example.com/a%2Fb/%7Bz%7D/%7Bx%7D/%7B-y%7D.png?a%3D1+2%26b%3D100%25%26c%3D"
                  "%C3%BC%23f&zmax=17&zmin=2&username=us+erA&password=p+wA%26%23%20%C3%BC"),
    "QGIS 4": ("type=xyz&url=https%3A%2F%2Ft.example.com%2Fa%252Fb%2F%7Bz%7D%2F%7Bx%7D%2F%7B-y%7D.png%3Fa%3D1%2B2%26b"
               "%3D100%2525%26c%3D%C3%BC%23f&zmax=17&zmin=2&username=us%2Ber%2541&password=p%2Bw%2541%26%23%20%C3"
               "%BC"),
}
QGIS_READ = {
    "QGIS 3.28": {"type": "xyz", "url": "https://t.example.com/a%2Fb/{z}/{x}/{-y}.png?a=1+2&b=100%25&c=\u00fc#f",
                  "zmax": "17", "zmin": "2", "username": "us+erA",
                  "password": "p+wA&# \u00fc"},  # pragma: allowlist secret
    "QGIS 4": {"type": "xyz", "url": "https://t.example.com/a%2Fb/{z}/{x}/{-y}.png?a=1+2&b=100%25&c=\u00fc#f",
               "zmax": "17", "zmin": "2", "username": "us+er%41",
               "password": "p+w%41&# \u00fc"},  # pragma: allowlist secret
}


def test_a_file_source_is_refused_as_not_http_in_every_form_qgis_reads_it():
    from mapflow_next.core.tile_layers import NOT_HTTP, tile_params, tile_source
    read = {
        # QGIS 3.28.15 wrote `type=xyz&url=file:///tmp/%7Bz%7D/%7Bx%7D/%7By%7D.png`; it reads no `url`
        "QGIS 3.28": {"path": "/tmp/{z}/{x}/{y}.png", "type": "xyz"},
        # QGIS 4.2.3 wrote `type=xyz&url=file%3A%2F%2F%2Ftmp%2F%7Bz%7D%2F%7Bx%7D%2F%7By%7D.png`
        "QGIS 4": {"path": "/tmp/{z}/{x}/{y}.png", "type": "xyz", "url": "file:///tmp/{z}/{x}/{y}.png"},
        # QGIS 4.2.3 reading a project file: the braces of the `url` stay encoded
        "QGIS 4 project file": {"path": "/tmp/{z}/{x}/{y}.png", "type": "xyz", "crs": "EPSG:3857", "format": None,
                                "url": "file:///tmp/%7Bz%7D/%7Bx%7D/%7By%7D.png"}}
    for parts in read.values():
        assert tile_params(tile_source(parts)) == (None, NOT_HTTP)


@pytest.mark.parametrize("version", sorted(QGIS_WROTE))
def test_the_parts_that_qgis_read_from_its_own_source_text_become_the_fields(version):
    from mapflow_next.core.tile_layers import tile_params, tile_source
    assert QGIS_WROTE[version].startswith("type=xyz&url=")
    source = tile_source(QGIS_READ[version])
    params, reason = tile_params(source)
    assert reason == "" and params.source_type == "TMS" and params.zooms == tuple(range(2, 18))
    # the address is not decoded again: %2F and %25 stay as QGIS reads them
    assert params.url == "https://t.example.com/a%2Fb/{z}/{x}/{y}.png?a=1+2&b=100%25&c=\u00fc#f"
    assert params.has_login and source.login == QGIS_READ[version]["username"]


# The source text that QGIS 3.24 and later write for the OpenStreetMap connection of the Browser, and the parts that
# `QgsProviderRegistry.decodeUri("wms", source)` reads from it (tests/e2e_flow.py `check_tile_layers` makes the same
# layer with QGIS on both versions). The empty `http-header:referer` is no header.
OSM_WROTE = ("http-header:referer=&type=xyz&url=https://tile.openstreetmap.org/%7Bz%7D/%7Bx%7D/%7By%7D.png"
             "&zmax=19&zmin=0")
OSM_READ = {"http-header:referer": "", "type": "xyz",
            "url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png", "zmax": "19", "zmin": "0"}


def test_an_empty_referer_or_header_of_a_qgis_connection_is_not_a_header():
    from mapflow_next.core.tile_layers import tile_params, tile_source
    assert OSM_WROTE.startswith("http-header:referer=&type=xyz")
    source = tile_source(OSM_READ)
    assert source.headers == () and not source.referer
    params, reason = tile_params(source)
    assert reason == "" and params.source_type == "XYZ" and params.zooms == tuple(range(0, 19 + 1)) \
        and not params.has_login
    # every empty form is no header: an empty `referer`, empty headers of any name, a blank value
    empty = dict(OSM_READ, referer="", **{"http-header:X-Key": "", "http-header:Accept": "  ",
                                          "http-header:other": None})
    assert tile_params(tile_source(empty))[1] == ""


def test_a_referer_or_header_with_a_value_refuses_the_layer():
    from mapflow_next.core.tile_layers import HEADERS, tile_params, tile_source
    for extra in ({"http-header:referer": "https://example.org"}, {"referer": "https://example.org"},
                  {"http-header:X-Key": "abc"}):
        assert tile_params(tile_source(dict(OSM_READ, **extra))) == (None, HEADERS)


def test_a_tile_source_never_shows_in_a_repr():
    from mapflow_next.core.tile_layers import tile_params
    source = _source("https://tiles.example.com/secret-key/{z}/{x}/{y}.png", login="the-login",
                     password="the-pass")  # pragma: allowlist secret
    params, _ = tile_params(source)
    for text in (repr(source), repr(params)):
        for secret in ("secret-key", "the-login", "the-pass", "tiles.example.com"):
            assert secret not in text


def test_xyz_layer_params():
    from mapflow_next.core.tile_layers import tile_params
    params, reason = tile_params(_source(zmin=2, zmax=17))
    assert reason == ""
    assert (params.source_type, params.url) == ("XYZ", "https://tiles.example.com/{z}/{x}/{y}.png")
    assert params.zooms == tuple(range(2, 18)) and params.default_zoom == 17
    assert params.meta_source == "xyz" and params.host == "tiles.example.com" and not params.has_login


def test_tms_layer_writes_minus_y_as_y():
    from mapflow_next.core.tile_layers import tile_params
    params, reason = tile_params(_source("https://t.example.com/{z}/{x}/{-y}.png"))
    assert reason == "" and params.source_type == "TMS" and params.meta_source == "tms"
    assert params.url == "https://t.example.com/{z}/{x}/{y}.png"


def test_quadkey_layer_with_q():
    from mapflow_next.core.tile_layers import tile_params
    params, reason = tile_params(_source("https://t.example.com/tiles/{q}.jpg"))
    assert reason == "" and params.source_type == "QUADKEY" and params.meta_source == "quadkey"
    assert params.url == "https://t.example.com/tiles/{q}.jpg"
    # {q} wins over x, y and z; a {-y} next to it stays as it is
    both, _ = tile_params(_source("https://t.example.com/{q}/{z}/{x}/{-y}.jpg"))
    assert both.source_type == "QUADKEY" and both.url == "https://t.example.com/{q}/{z}/{x}/{-y}.jpg"


def test_the_address_is_used_as_it_is_given():
    from mapflow_next.core.tile_layers import tile_params
    # the parts are decoded by QGIS: a `%25` and a `%2F` in them are part of the address and stay
    kept, _ = tile_params(_source("https://t.example.com/a%2Fb/{z}/{x}/{y}.png?q=100%25"))
    assert kept.url == "https://t.example.com/a%2Fb/{z}/{x}/{y}.png?q=100%25"
    # an address with a key in its query
    keyed, _ = tile_params(_source("https://t.example.com/{z}/{x}/{y}.png?key=a&b=c"))
    assert keyed.url == "https://t.example.com/{z}/{x}/{y}.png?key=a&b=c"


@pytest.mark.parametrize("url", ["https://t.example.com/tiles.png", "https://t.example.com/{z}/{x}.png",
                                 "https://t.example.com/{x}/{y}.png", "https://t.example.com/{Z}/{X}/{Y}.png"])
def test_an_address_without_placeholders_is_refused(url):
    from mapflow_next.core.tile_layers import NO_PLACEHOLDERS, tile_params
    assert tile_params(_source(url)) == (None, NO_PLACEHOLDERS)


@pytest.mark.parametrize("url", ["file:///tmp/{z}/{x}/{y}.png", "ftp://t.example.com/{z}/{x}/{y}.png",
                                 "/data/{z}/{x}/{y}.png", "http:///{z}/{x}/{y}.png"])
def test_an_address_that_is_not_http_is_refused(url):
    from mapflow_next.core.tile_layers import NOT_HTTP, tile_params
    assert tile_params(_source(url)) == (None, NOT_HTTP)


@pytest.mark.parametrize("host", [
    "localhost", "LOCALHOST.", "app.localhost", "127.0.0.1", "127.1", "0x7f.0.0.1", "2130706433", "0.0.0.0",
    "10.0.0.5", "172.16.0.1", "172.31.255.1", "192.168.1.1", "169.254.1.1", "100.64.0.1", "[::1]", "[fd00::1]",
    "[fe80::1]", "[::ffff:127.0.0.1]", "intranet", "tiles.local", "Tiles.LOCAL"])
def test_a_private_host_is_refused(host):
    from mapflow_next.core.tile_layers import PRIVATE_HOST, tile_params
    url = f"http://{host}:8080/{{z}}/{{x}}/{{y}}.png"
    assert tile_params(_source(url)) == (None, PRIVATE_HOST)


@pytest.mark.parametrize("host", ["tiles.example.com", "8.8.8.8", "172.15.0.1", "172.32.0.1", "100.63.255.1",
                                  "100.128.0.1", "[2001:4860:4860::8888]", "user:pw@tiles.example.com",
                                  "{s}.tile.example.com"])
def test_a_public_host_is_offered(host):
    from mapflow_next.core.tile_layers import tile_params
    params, reason = tile_params(_source(f"https://{host}/{{z}}/{{x}}/{{y}}.png"))
    assert reason == "" and params is not None


def test_the_private_host_check_sends_no_dns_request(monkeypatch):
    import socket
    from mapflow_next.core.tile_layers import private_host, tile_params

    def refuse(*args, **kwargs):
        raise AssertionError("a DNS request was made")
    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getfqdn"):
        monkeypatch.setattr(socket, name, refuse)
    for host in ("tiles.example.com", "internal.corp.example", "localhost", "10.0.0.1", "127.1", "intranet"):
        private_host(host)
        tile_params(_source(f"https://{host}/{{z}}/{{x}}/{{y}}.png"))


def test_host_of_takes_the_host_only_and_never_raises():
    from mapflow_next.core.tile_layers import host_of
    with_user = "https://User:pw@Tiles.Example.com:8443/{z}/{x}/{y}.png?key=1"  # pragma: allowlist secret
    assert host_of(with_user) == "tiles.example.com"
    assert host_of("https://[::1]:80/x") == "::1"
    for bad in ("", "not an address", "https://[bad/x", "http://a:port/x", "ftp:"):
        assert isinstance(host_of(bad), str)


def test_user_info_and_port_do_not_hide_a_private_host():
    from mapflow_next.core.tile_layers import PRIVATE_HOST, tile_params
    url = "https://me:pw@192.168.0.2:8443/{z}/{x}/{y}.png"  # pragma: allowlist secret
    assert tile_params(_source(url))[1] == PRIVATE_HOST


def test_a_referer_or_a_header_is_refused():
    from mapflow_next.core.tile_layers import HEADERS, tile_params
    assert tile_params(_source(referer=True)) == (None, HEADERS)
    assert tile_params(_source(headers=("X-Key",))) == (None, HEADERS)


def test_a_login_is_a_username_with_a_password_or_a_basic_configuration():
    from mapflow_next.core.tile_layers import tile_params
    assert tile_params(_source(login="u", password="p"))[0].has_login  # pragma: allowlist secret
    assert tile_params(_source(auth_method="Basic"))[0].has_login
    assert not tile_params(_source())[0].has_login
    # a username alone, or a password alone, is not a login that can be sent
    assert not tile_params(_source(login="u"))[0].has_login
    assert not tile_params(_source(password="p"))[0].has_login  # pragma: allowlist secret


@pytest.mark.parametrize("method", ["APIHeader", "OAuth2", "PKI-PKCS#12", "?"])
def test_an_authentication_configuration_that_is_not_basic_is_refused(method):
    from mapflow_next.core.tile_layers import NOT_BASIC, tile_params
    assert tile_params(_source(auth_method=method)) == (None, NOT_BASIC)


def test_the_first_reason_of_the_spec_list_wins():
    from mapflow_next.core import tile_layers as t
    every = dict(referer=True, auth_method="OAuth2", zmin=30)
    assert t.tile_params(_source("https://localhost/x.png", **every))[1] == t.NO_PLACEHOLDERS
    assert t.tile_params(_source("ftp://localhost/{z}/{x}/{y}", **every))[1] == t.NOT_HTTP
    assert t.tile_params(_source("https://localhost/{z}/{x}/{y}", **every))[1] == t.PRIVATE_HOST
    assert t.tile_params(_source(**every))[1] == t.HEADERS
    assert t.tile_params(_source(auth_method="OAuth2", zmin=30))[1] == t.NOT_BASIC
    assert t.tile_params(_source(zmin=30))[1] == t.NO_ZOOM


def test_the_zooms_offered_follow_the_layer_and_stop_at_21():
    from mapflow_next.core.tile_layers import NO_ZOOM, tile_params, zoom_choices
    assert zoom_choices(2, 17) == tuple(range(2, 18))
    assert zoom_choices(None, None) == tuple(range(0, 19))      # QGIS's own range when the source has none
    assert zoom_choices(None, 10) == tuple(range(0, 11))
    assert zoom_choices(5, None) == tuple(range(5, 19))
    assert zoom_choices(0, 25) == tuple(range(0, 22))           # no zoom above 21
    assert zoom_choices(-3, 4) == (0, 1, 2, 3, 4)
    assert zoom_choices(19, 20) == (19, 20) and zoom_choices(22, 25) == () and zoom_choices(10, 5) == ()
    assert tile_params(_source(zmin=22, zmax=25)) == (None, NO_ZOOM)
    assert tile_params(_source(zmin=10, zmax=5)) == (None, NO_ZOOM)


def test_the_default_zoom_is_18_or_the_nearest_the_form_offers():
    from mapflow_next.core.tile_layers import nearest_zoom, tile_params
    assert tile_params(_source(zmin=2, zmax=21))[0].default_zoom == 18
    assert tile_params(_source(zmin=0, zmax=12))[0].default_zoom == 12
    assert tile_params(_source(zmin=19, zmax=20))[0].default_zoom == 19
    assert tile_params(_source(zmin=0, zmax=25))[0].zooms[-1] == 21
    assert nearest_zoom((17, 18, 19), 18) == 18 and nearest_zoom((10, 11), None) == 11
    assert nearest_zoom((16, 17, 19, 20), 18) == 19          # a tie goes to the higher zoom
    assert nearest_zoom((5, 6), 18) == 6 and nearest_zoom((20, 21), 3) == 20


def test_user_defined_fields():
    from mapflow_next.core.tile_layers import tile_params, user_defined
    xyz = tile_params(_source())[0]
    assert user_defined(xyz, 17) == {"sourceType": "XYZ", "url": "https://tiles.example.com/{z}/{x}/{y}.png",
                                     "zoom": 17, "crs": "epsg:3857"}
    tms = tile_params(_source("https://t.example.com/{z}/{x}/{-y}.png"))[0]
    assert user_defined(tms, 18)["url"] == "https://t.example.com/{z}/{x}/{y}.png"
    assert user_defined(tms, 18)["sourceType"] == "TMS"
    with_login = user_defined(xyz, 17, ("u", "p"))  # pragma: allowlist secret
    assert with_login["rasterLogin"] == "u" and with_login["rasterPassword"] == "p"  # pragma: allowlist secret
    # the fields are absent, never empty, unless both exist
    for login, password in (("", ""), ("u", ""), ("", "p")):
        body = user_defined(xyz, 17, (login, password))
        assert "rasterLogin" not in body and "rasterPassword" not in body


def test_match_offer_takes_the_same_address_and_source_type():
    from mapflow_next.core.tile_layers import TileOffer, match_offer, tile_params
    xyz = tile_params(_source())[0]
    tms = tile_params(_source("https://tiles.example.com/{z}/{x}/{-y}.png"))[0]
    refused = TileOffer("c", "Refused", None, "reason")
    offers = [refused, TileOffer("a", "A", xyz), TileOffer("b", "B", tms)]
    assert match_offer(offers, xyz.url, "XYZ").layer_id == "a"
    assert match_offer(offers, tms.url, "tms").layer_id == "b"
    # the same address with another source type does not match
    assert match_offer([TileOffer("a", "A", xyz)], xyz.url, "TMS") is None
    assert match_offer(offers, "https://other.example.com/{z}/{x}/{y}.png", "XYZ") is None
    assert not refused.usable and offers[1].usable


def test_hide_addresses_keeps_the_host_only():
    from mapflow_next.core.tile_layers import hide_address_params, hide_addresses
    assert hide_addresses("The basemap https://tiles.example.com/KEY123/{z}/{x}/{y}.png?token=abc is forbidden") == \
        "The basemap tiles.example.com is forbidden"
    with_user = "a http://u:pw@h.example.com:81/x and HTTPS://F.example.org/y."  # pragma: allowlist secret
    assert hide_addresses(with_user) == "a h.example.com and f.example.org"
    assert hide_addresses("nothing here, 10 km") == "nothing here, 10 km"
    assert hide_addresses("read s3://bucket/key.tif") == "read s3://bucket/key.tif"
    assert hide_addresses("see http:///x") == "see an address"
    assert hide_address_params({"url": "https://t.example.com/KEY/{z}", "n": 3, "list": ["http://a.example.com/k"],
                                "inner": {"x": "https://b.example.com/k?key=1"}}) == \
        {"url": "t.example.com", "n": 3, "list": ["a.example.com"], "inner": {"x": "b.example.com"}}


def test_server_refusals_show_the_host_and_never_the_address():
    from mapflow_next.core.messages import describe
    address = "https://tiles.example.com/KEY123/{z}/{x}/{y}.png?token=abc"
    text = describe("source-validator.UrlBlacklisted", {"url": address})
    assert "tiles.example.com" in text and "KEY123" not in text and "token" not in text
    assert text.startswith("The specified basemap tiles.example.com is forbidden")
    # a template that names a parse error with the address in it
    text = describe("source-validator.UrlFormatInvalid", {"parse_error_message": f"bad {address}"})
    assert "KEY123" not in text and "tiles.example.com" in text
    # an unknown code: the fallback list of parameters, and the server's own message
    text = describe("unknown.Code", {"url": address, "zoom": 5})
    assert "KEY123" not in text and "tiles.example.com" in text and "zoom: 5" in text
    text = describe("unknown.Code", {}, f"Cannot read {address} (404)")
    assert "KEY123" not in text and "tiles.example.com" in text
    text = describe("dataloader.TileNotLoaded", {"tile_location": address, "status": 403})
    assert "KEY123" not in text and "403" in text
    # messages without an address are unchanged
    assert describe("source-validator.ZoomMustBeInteger", {"actual_zoom": "x"}) == \
        "Zoom must be either empty, or integer, got x"


def test_the_setting_key_is_the_one_of_the_spec():
    from mapflow_next import settings
    assert settings.SKIP_TILE_LOGIN_ALERT == "skip_tile_login_alert"
    spec = (Path(__file__).resolve().parents[1] / "spec" / "003_local_storage.md").read_text(encoding="utf-8")
    assert "`skip_tile_login_alert`" in spec


def _tile_choice(url="https://tiles.example.com/{z}/{x}/{y}.png", zoom=None, layer_id="layer-1", name="Tiles",
                 **parts):
    from mapflow_next.core.tile_layers import TileOffer, tile_params
    params, reason = tile_params(_source(url, **parts))
    assert reason == ""
    return ImageryChoice.from_tile(TileOffer(layer_id, name, params), zoom)


def _tile_draft(imagery):
    geometry = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    draft = RunDraft(model=Model.from_api(BUILDINGS), aoi=AreaOfInterest("Old town", geometry, 12.0))
    draft.imagery = imagery
    return draft


def test_a_tile_choice_takes_the_nearest_zoom_and_names_the_layer():
    choice = _tile_choice(zoom=None, zmin=2, zmax=14)
    assert (choice.kind, choice.zoom, choice.tile_layer_id) == ("tile", 14, "layer-1")
    assert choice.label == "Tiles · zoom 14" and choice.source_name == "QGIS tile layer"
    assert _tile_choice(zoom=30, zmax=25).zoom == 21 and _tile_choice(zoom=5, zmin=8, zmax=12).zoom == 8
    assert _tile_choice(zoom=19, zmax=21).zoom == 19
    assert choice.price_per_km2 is None


@pytest.mark.parametrize("url,kind,source,sent", [
    ("https://t.example.com/{z}/{x}/{y}.png", "XYZ", "xyz", "https://t.example.com/{z}/{x}/{y}.png"),
    ("https://t.example.com/{z}/{x}/{-y}.png", "TMS", "tms", "https://t.example.com/{z}/{x}/{y}.png"),
    ("https://t.example.com/{q}.jpg", "QUADKEY", "quadkey", "https://t.example.com/{q}.jpg")])
def test_tile_layer_payloads(url, kind, source, sent):
    draft = _tile_draft(_tile_choice(url, zoom=17))
    body = draft.payload("project-1", "4.0.0")
    assert body["params"] == {"sourceParams": {"userDefined": {"sourceType": kind, "url": sent, "zoom": 17,
                                                               "crs": "epsg:3857"}}}
    assert body["meta"] == {"source-app": "qgis", "source": source, "version": "4.0.0"}
    assert body["geometry"] == draft.aoi.geometry          # the area is submitted whole


def test_tile_layer_payload_with_and_without_the_login():
    draft = _tile_draft(_tile_choice(zoom=17, login="u", password="p"))  # pragma: allowlist secret
    plain = draft.payload("project-1")["params"]["sourceParams"]["userDefined"]
    assert "rasterLogin" not in plain and "rasterPassword" not in plain
    sent = draft.payload("project-1", credentials=("u", "p"))["params"]["sourceParams"]  # pragma: allowlist secret
    assert sent["userDefined"]["rasterLogin"] == "u"
    assert sent["userDefined"]["rasterPassword"] == "p"  # pragma: allowlist secret
    # the credentials go into userDefined only, and the other kinds ignore them
    provider = _tile_draft(ImageryChoice.from_provider(DataProvider.from_api(MAPBOX), 18))
    body = provider.payload("project-1", credentials=("u", "p"))  # pragma: allowlist secret
    assert body["params"] == {"sourceParams": {"dataProvider": {"providerName": "mapbox", "zoom": "18"}}}


def test_a_tile_layer_has_no_known_price_and_no_footprint_rule():
    draft = _tile_draft(_tile_choice(zoom=17))
    assert draft.estimate().imagery_price is None and draft.estimate().credits is None
    assert draft.coverage is None and draft.processed_area is draft.aoi
    project = Project.from_api(PROJECT)
    assert draft.issues(project, UserStatus.from_api(STATUS)) == []
    # the area checks of § AOI area limit still apply
    big = _tile_draft(_tile_choice(zoom=17))
    big.aoi.area_km2 = 1000.0
    assert any(issue.field == "area" and "allows" in issue.text for issue in big.issues(project, None))


def test_the_choice_identity_tells_layers_and_zooms_apart():
    a, b = _tile_choice(zoom=17), _tile_choice(zoom=18)
    c = _tile_choice(zoom=17, layer_id="layer-2")
    d = _tile_choice("https://other.example.com/{z}/{x}/{y}.png", zoom=17)
    assert len({a.identity, b.identity, c.identity, d.identity}) == 4
    assert a.identity == _tile_choice(zoom=17).identity
    provider = ImageryChoice.from_provider(DataProvider.from_api(MAPBOX), 18)
    assert provider.identity != a.identity and provider.identity == \
        ImageryChoice.from_provider(DataProvider.from_api(MAPBOX), 18).identity


def test_a_processing_with_user_defined_imagery_keeps_the_host_and_never_the_login():
    item = processing_json("p-1")
    item["params"] = {"sourceParams": {"userDefined": {
        "sourceType": "tms", "url": "https://t.example.com/KEY/{z}/{x}/{y}.png", "zoom": 17, "crs": "epsg:3857",
        "rasterLogin": "the-login", "rasterPassword": "the-pass"}}}  # pragma: allowlist secret
    source = Processing.from_api(item).source
    assert (source.kind, source.zoom, source.source_type) == ("custom", 17, "TMS")
    assert source.url == "https://t.example.com/KEY/{z}/{x}/{y}.png" and source.host == "t.example.com"
    assert "KEY" not in repr(source)                              # the address is not in a repr
    assert "the-login" not in str(vars(source)) and "the-pass" not in str(vars(source))   # …and the login is not kept
    # no address at all
    item["params"] = {"sourceParams": {"userDefined": {"zoom": 12}}}
    bare = Processing.from_api(item).source
    assert (bare.kind, bare.url, bare.host) == ("custom", "", "")


# ---------- the tile source in an answer about a processing never reaches a report, a log line or a message ----------

_USER_DEFINED_ANSWER = {
    "sourceType": "XYZ", "url": "https://tiles.example.com:8443/KEYPATH77/{z}/{x}/{y}.png?token=TOKQUERY88&v=2",
    "zoom": 17, "crs": "epsg:3857", "rasterLogin": "the-login-91",
    "rasterPassword": "the-pass-92"}  # pragma: allowlist secret
_TILE_SECRETS = ("KEYPATH77", "TOKQUERY88", "the-login-91", "the-pass-92", "{y}.png")


def _processing_answer(pid, user_defined=None):
    item = processing_json(pid)
    item["params"] = {"sourceParams": {"userDefined": dict(user_defined or _USER_DEFINED_ANSWER)}}
    return item


@pytest.mark.parametrize("shape", ["list", "one", "indented", "cut", "repr"])
def test_the_tile_source_of_an_answer_is_cut_to_its_host_and_its_login_is_removed(shape):
    import json
    from mapflow_next.core.report import hide_tile_source, redact
    first, second = _processing_answer("p-1"), _processing_answer("p-2")
    plain = processing_json("p-3")                                      # a processing with no tile source
    if shape == "one":
        text = json.dumps(first)
    elif shape == "repr":
        text = repr({"results": [first, plain], "total": 2})
    elif shape == "indented":
        text = json.dumps({"results": [first, plain, second], "total": 3}, indent=2)
    else:
        text = json.dumps({"results": [plain, first, second], "total": 3})
        if shape == "cut":
            text = text[:text.index("KEYPATH77") + 4]                    # a text that was cut in the address
    for hidden in (hide_tile_source(text), redact(text)):
        assert not [secret for secret in _TILE_SECRETS if secret in hidden]
        assert "https://tiles.example.com:8443" in hidden
        assert "p-1" in hidden and "Buildings" in hidden                 # what support needs stays
    if shape not in ("cut", "repr"):
        parsed = json.loads(hide_tile_source(text))                      # the shape stays JSON
        answers = [parsed] if shape == "one" else parsed["results"]
        for answer in answers:
            user_defined = answer["params"]["sourceParams"].get("userDefined")
            if user_defined is None:
                continue                                                  # the processing with no tile source
            assert user_defined["url"] == "https://tiles.example.com:8443"
            assert user_defined["rasterLogin"] == "[removed]" and user_defined["rasterPassword"] == "[removed]"
            assert user_defined["zoom"] == 17 and user_defined["sourceType"] == "XYZ"
        with_source = sum("userDefined" in a["params"]["sourceParams"] for a in answers)
        assert with_source == (1 if shape == "one" else 2)


def test_a_text_with_no_tile_source_is_not_changed():
    import json
    from mapflow_next.core.report import hide_tile_source
    text = json.dumps({"results": [processing_json("p-1")], "url": "https://x.example.com/a/b?c=d"})
    assert hide_tile_source(text) == text
    assert hide_tile_source("") == ""


def test_the_tile_source_is_cut_whatever_the_quotes_and_the_escapes():
    from mapflow_next.core.report import address_origin, hide_tile_source
    escaped = r'{"userDefined": {"url": "https:\/\/t.example.com\/KEYPATH77\/{z}.png", "rasterLogin": "us\"er"}}'
    hidden = hide_tile_source(escaped)
    assert "KEYPATH77" not in hidden and "us\\" not in hidden and "https://t.example.com" in hidden
    with_user_info = "https://user:pw@[2001:db8::1]:81/a/b?c"  # pragma: allowlist secret
    assert address_origin(with_user_info) == "https://[2001:db8::1]:81"
    assert address_origin("not an address") == "[removed]"


def test_a_request_body_with_a_tile_source_is_known_wherever_it_sits():
    from mapflow_next.core.tile_layers import has_tile_source
    assert has_tile_source({"params": {"sourceParams": {"userDefined": {"url": "x"}}}})
    assert has_tile_source({"a": [{"b": {"userDefined": {}}}]})
    assert not has_tile_source({"params": {"sourceParams": {"dataProvider": {}}}})
    assert not has_tile_source(None) and not has_tile_source("userDefined") and not has_tile_source([1, {"a": 2}])


def test_search_area_text_reads_the_too_large_refusal():
    from mapflow_next.core.failures import BACKGROUND_SEARCH_NOTE, search_area_text
    text = search_area_text("Too large extent of AOI (gotArea: 701687808, allowedArea: 250000000)")
    assert text == ("The area is too large to search here: 702 km², the limit is 250 km². Choose a smaller area. "
                    + BACKGROUND_SEARCH_NOTE)
    assert search_area_text("too large extent of aoi") == ("The area is too large to search here. Choose a "
                                                           "smaller area. " + BACKGROUND_SEARCH_NOTE)
    assert search_area_text("gotArea: 1500000.5, allowedArea: 1000000").startswith(
        "The area is too large to search here: 1.50 km², the limit is 1.00 km².")
    for other in ("", "Invalid value for: body", "Bad gateway"):
        assert search_area_text(other) is None


# ---------- sort orders (spec/002_A, spec/002_B § Plugin behaviour) ----------

def test_both_lists_are_newest_first_by_default_and_each_order_is_a_request_body():
    from mapflow_next.core.sorting import DEFAULT_SORT, PROCESSING_SORTS, PROJECT_SORTS, find
    for orders in (PROJECT_SORTS, PROCESSING_SORTS):
        assert orders[0].key == DEFAULT_SORT
        assert orders[0].body == {"sortBy": "CREATED", "sortOrder": "DESC"}
        assert find(orders, None) is orders[0] and find(orders, "no such order") is orders[0]
        assert len({o.key for o in orders}) == len(orders)
    assert find(PROJECT_SORTS, "updated").body == {"sortBy": "UPDATED", "sortOrder": "DESC"}
    assert find(PROJECT_SORTS, "name").body == {"sortBy": "NAME", "sortOrder": "ASC"}
    assert find(PROCESSING_SORTS, "oldest").body == {"sortBy": "CREATED", "sortOrder": "ASC"}


def test_pinned_projects_take_the_order_of_the_list():
    from datetime import datetime, timezone
    from mapflow_next.core.sorting import PROJECT_SORTS, arrange, find

    def at(day):
        return datetime(2026, 11, day, tzinfo=timezone.utc)
    rows = [("b", at(2), at(9)), ("A", at(5), None), ("c", None, at(1)), ("d", at(1), at(3))]

    def order(key):
        return [r[0] for r in arrange(rows, find(PROJECT_SORTS, key), lambda r: r[1], lambda r: r[2],
                                      lambda r: r[0])]
    assert order("newest") == ["A", "b", "d", "c"]          # no date: last, either way
    assert order("oldest") == ["d", "b", "A", "c"]
    assert order("updated") == ["b", "d", "c", "A"]
    assert order("name") == ["A", "b", "c", "d"]


def test_a_refreshed_page_keeps_the_rows_below_it_in_any_order():
    from mapflow_next.services.processings import _merge
    shown = [Processing.from_api(processing_json(f"p{n}", "OK", 100, name=f"P{n}")) for n in range(5)]
    fresh = [Processing.from_api(processing_json(f"p{n}", "OK", 100, name=f"P{n}")) for n in (0, 2)]
    # Not newest first: the rows past the page's length stay, whatever their dates
    assert [p.id for p in _merge(fresh, shown, complete=False, newest_first=False)] == ["p0", "p2", "p3", "p4"]
    assert [p.id for p in _merge(fresh, shown, complete=True, newest_first=False)] == ["p0", "p2"]


# ---------- custom models of the account (kind: custom in /user/status) ----------

def test_the_run_form_offers_every_model_of_the_status_the_project_does_not_list():
    from mapflow_next.core.models import Model, is_linked, offered_models
    from .fixtures import BUILDINGS, CUSTOM_SOLAR, LAB_POOLS
    default = dict(LAB_POOLS, id="wd-two-sources", name="Two images", kind="default")
    status = UserStatus.from_api(dict(STATUS, models=STATUS["models"] + [CUSTOM_SOLAR, LAB_POOLS, default]))
    project = [Model.from_api(BUILDINGS)]
    offered = offered_models(project, status)
    # The project's first; then the custom ones; then the others, in the order of the status; each once
    assert [m.id for m in offered] == ["wd-buildings", "wd-custom-solar", "wd-forest", "wd-roads", "wd-lab-pools",
                                       "wd-two-sources"]
    assert offered[0] is project[0]
    # A "default" and a "lab" model the project doesn't list are offered and count as not linked
    for model_id in ("wd-lab-pools", "wd-two-sources"):
        model = next(m for m in offered if m.id == model_id)
        assert not is_linked(model, project)
    assert is_linked(offered[0], project)
    # Without a status the project's models are all there is
    assert offered_models(project, None) == project


def test_the_status_lists_the_account_models_with_their_kind():
    from .fixtures import CUSTOM_ROOFS, CUSTOM_SOLAR, LAB_POOLS
    extra = [CUSTOM_SOLAR, LAB_POOLS, CUSTOM_ROOFS, CUSTOM_SOLAR]
    status = UserStatus.from_api(dict(STATUS, models=STATUS["models"] + extra))
    assert [m.id for m in status.models] == ["wd-buildings", "wd-forest", "wd-roads", "wd-custom-solar",
                                             "wd-lab-pools", "wd-custom-roofs"]       # each once
    assert [m.kind for m in status.models] == ["", "", "", "custom", "lab", "custom"]
    # Custom only (not Lab, not Mapflow's), newest first
    assert [m.id for m in status.custom_models] == ["wd-custom-roofs", "wd-custom-solar"]
    solar = status.custom_models[1]
    assert (solar.display_name, solar.recommended_zoom, solar.base_price) == ("[custom] Solar farms v2", 19, 12)
    assert status.custom_models[0].recommended_zoom is None
    assert UserStatus.from_api(STATUS).custom_models == []
    # Each poll compares the answer with the one before: the same answer is the same status
    assert UserStatus.from_api(dict(STATUS, models=[CUSTOM_SOLAR])) == UserStatus.from_api(
        dict(STATUS, models=[CUSTOM_SOLAR]))


def test_each_custom_model_is_a_card_in_the_custom_section_and_sets_its_own_model():
    from mapflow_next.core.scenarios import account_scenario, model_title
    from .fixtures import CUSTOM_ROOFS, CUSTOM_SOLAR
    solar, roofs = Model.from_api(CUSTOM_SOLAR), Model.from_api(CUSTOM_ROOFS)
    assert model_title(solar) == "Solar farms v2" and model_title(roofs) == "Roofs test site"
    card = account_scenario(solar)
    assert card.id == "model:wd-custom-solar" and card.categories == ["custom"] and card.account
    assert not card.custom                      # usable at once: no "On request"
    assert card.sets_model and card.zoom == 19 and card.best_short == "zoom 19"
    assert card.price_short == "12 cr/km² + imagery" and card.short == "Solar farm outlines (a test model)"
    assert account_scenario(roofs).price_short == "Price in the run form"
    assert account_scenario(roofs).zoom is None
    # Resolved by id, never by keywords: a project model with a similar name is not it
    lookalike = Model(id="wd-other", name="Solar farms v2")
    assert resolve(card, [lookalike]).model is None
    assert resolve(card, [lookalike, solar]).model is solar


def test_the_catalogue_puts_the_account_models_first_in_custom_and_takes_them_away():
    from .fixtures import CUSTOM_ROOFS, CUSTOM_SOLAR
    catalogue = Catalogue.load(RESOURCES / "scenarios")
    static_custom = [s.id for s in catalogue.in_category("custom")]
    popular = [s.id for s in catalogue.popular(4)]
    models = [Model.from_api(CUSTOM_ROOFS), Model.from_api(CUSTOM_SOLAR)]
    assert catalogue.set_account_models(models) is True
    assert catalogue.set_account_models(models) is False            # the same models: nothing to redraw
    assert [s.id for s in catalogue.in_category("custom")] == ["model:wd-custom-roofs", "model:wd-custom-solar",
                                                               *static_custom]
    assert catalogue.get("model:wd-custom-solar").title == "Solar farms v2"
    assert [s.id for s in catalogue.popular(4)] == popular            # never among the popular ones
    assert "model:wd-custom-solar" in [s.id for s in catalogue.search("solar farms")]
    assert scenario_for_model(catalogue, models[1], []).id == "model:wd-custom-solar"
    assert catalogue.set_account_models([]) is True
    assert [s.id for s in catalogue.in_category("custom")] == static_custom
    assert catalogue.get("model:wd-custom-solar") is None


# ---------- lab models (GET /models/lab; spec/002_api.md § The account's models) ----------

def _lab_item(model, on_account=False):
    return {"workflowDef": model, "activeOnAccount": on_account, "activeProjectIds": []}


def test_lab_models_come_from_their_catalog_marked_lab():
    from mapflow_next.core.models import lab_models
    from .fixtures import LAB_POOLS, TWO_SOURCES
    change = dict(TWO_SOURCES, id="wd-lab-cd", name="Buildings change detection", kind=None)
    models = lab_models([_lab_item(LAB_POOLS), _lab_item(change, True), {"workflowDef": None}, "x",
                         {"workflowDef": {"name": "no id"}}])
    assert [(m.id, m.kind, m.is_lab, m.own_card) for m in models] == [
        ("wd-lab-pools", "lab", True, True), ("wd-lab-cd", "lab", True, True)]
    assert models[1].source_count == 2
    assert lab_models(None) == [] and lab_models({"items": []}) == [] and lab_models([]) == []


def test_the_run_form_offers_the_lab_models_nobody_lists_after_the_others():
    from mapflow_next.core.models import is_linked, lab_models, offered_models
    from .fixtures import CUSTOM_SOLAR, LAB_POOLS
    cd = dict(BUILDINGS, id="wd-lab-cd", name="Buildings change detection", kind="lab",
              sources=[{"index": 0, "label": "image1"}, {"index": 1, "label": "image2"}])
    lab = lab_models([_lab_item(LAB_POOLS, True), _lab_item(cd)])
    status = UserStatus.from_api(dict(STATUS, models=STATUS["models"] + [CUSTOM_SOLAR, LAB_POOLS]))
    project = [Model.from_api(BUILDINGS), Model.from_api(dict(cd, kind=""))]       # the project links the CD
    offered = offered_models(project, status, lab)
    assert [m.id for m in offered] == ["wd-buildings", "wd-lab-cd", "wd-custom-solar", "wd-forest", "wd-roads",
                                       "wd-lab-pools"]
    assert offered[1].is_lab                     # a project's model is marked as the lab list says
    alone = offered_models([Model.from_api(BUILDINGS)], status, lab)
    assert [m.id for m in alone][-2:] == ["wd-lab-pools", "wd-lab-cd"] and not is_linked(alone[-1], project[:1])
    assert offered_models(project[:1], None, lab)[-2:] == lab


def test_lab_models_are_cards_after_the_custom_ones_and_no_scenario_takes_them(catalogue):
    from mapflow_next.core.models import lab_models, own_card_models
    from mapflow_next.core.scenarios import account_scenario
    from .fixtures import CUSTOM_SOLAR, LAB_POOLS
    cd = dict(BUILDINGS, id="wd-lab-cd", name="Buildings change detection", displayName="Buildings change detection",
              description="", sources=[{"index": 0, "label": "image1"}, {"index": 1, "label": "image2"}])
    lab = lab_models([_lab_item(LAB_POOLS), _lab_item(cd)])
    status = UserStatus.from_api(dict(STATUS, models=STATUS["models"] + [CUSTOM_SOLAR, LAB_POOLS]))
    assert [m.id for m in own_card_models(status, lab)] == ["wd-custom-solar", "wd-lab-pools", "wd-lab-cd"]
    assert [m.id for m in own_card_models(None, lab)] == ["wd-lab-pools", "wd-lab-cd"]
    card = account_scenario(lab[1])
    assert card.lab and card.account and card.categories == ["custom"] and card.images == "2 images"
    assert card.short == "A new Mapflow model, still in the lab." and "lab" in card.long
    assert not account_scenario(Model.from_api(CUSTOM_SOLAR)).lab
    # "Buildings change detection" never stands in for Mapflow's Buildings
    assert resolve(catalogue.get("buildings"), [lab[1]]).model is None
    assert resolve(catalogue.get("buildings"), [lab[1], Model.from_api(BUILDINGS)]).model.id == "wd-buildings"
    catalogue.set_account_models(own_card_models(status, lab))
    try:
        custom = [s.id for s in catalogue.in_category("custom")]
        assert custom[:3] == ["model:wd-custom-solar", "model:wd-lab-pools", "model:wd-lab-cd"]
        assert resolve(catalogue.get("model:wd-lab-cd"), [lab[1]]).model is lab[1]
        assert scenario_for_model(catalogue, lab[1], []).id == "model:wd-lab-cd"
    finally:
        catalogue.set_account_models([])


def test_the_default_project_is_called_home():
    """As in Mapflow Web: the default project is Home, for processings in no project; the others keep their name."""
    me = "me@example.com"
    default = Project.from_api(dict(PROJECT, isDefault=True), me)
    other = Project.from_api(dict(PROJECT, isDefault=False, name=""), me)
    named = Project.from_api(dict(PROJECT, isDefault=False), me)
    assert default.title == "Home" and other.title == "Untitled project" and named.title == PROJECT["name"]


def test_mapflow_scenarios_never_take_an_account_custom_model_by_keyword(catalogue):
    """An account custom model named "Forest" must not replace Mapflow's "Forest and trees" in the stock
    scenarios, nor stand in for it in a project that lacks it: it has its own card, matched by id."""
    from .fixtures import CUSTOM_SOLAR
    mine = Model.from_api(dict(CUSTOM_SOLAR, id="wd-my-forest", name="Forest", displayName="Forest"))
    with_forest = [Model.from_api(BUILDINGS), Model.from_api(FOREST), mine]
    for scenario_id in ("forest", "veg-height", "crowns"):
        assert resolve(catalogue.get(scenario_id), with_forest).model.id == "wd-forest", scenario_id
        assert resolve(catalogue.get(scenario_id), [Model.from_api(BUILDINGS), mine]).model is None, scenario_id
    catalogue.set_account_models([mine])
    try:
        assert resolve(catalogue.get("model:wd-my-forest"), with_forest).model.id == "wd-my-forest"
        assert scenario_for_model(catalogue, mine, []).id == "model:wd-my-forest"
        assert catalogue.in_category("all")[-1].id == "model:wd-my-forest"     # after Mapflow's in "All"
        assert catalogue.in_category("custom")[0].id == "model:wd-my-forest"   # first in its own section
    finally:
        catalogue.set_account_models([])


def test_my_imagery_view_does_not_reload_when_nothing_changed():
    from mapflow_next.core.sorting import MOSAIC_SORTS
    from mapflow_next.services.imagery import Imagery
    asked = []

    class Api:
        def mosaic_page(self, offset, limit, query, done, failed=None, sort=None):
            asked.append((offset, limit, query, sort.key))
            done([], 0, False)

        def __getattr__(self, name):
            return lambda *a, **k: 0

    imagery = Imagery(Api())
    imagery.set_view(query="beir")
    imagery.set_view(query="beir ")                     # a trailing space: the same search
    imagery.set_view(sort=MOSAIC_SORTS[0])              # the same order
    assert [a[2] for a in asked] == ["beir"]
    imagery.set_view(sort=MOSAIC_SORTS[2])
    assert asked[-1][3] == "name" and len(asked) == 2


def test_my_imagery_refresh_waits_for_a_show_more_on_its_way():
    """The listing's refresh must not drop a "Show more" page of the view: it follows it instead."""
    from mapflow_next.core.models import Mosaic
    from mapflow_next.core.sorting import MOSAIC_SORTS
    from mapflow_next.services.imagery import Imagery
    pending = []

    class Api:
        def mosaic_page(self, offset, limit, query, done, failed=None, sort=None):
            pending.append((offset, limit, done))

        def __getattr__(self, name):
            return lambda *a, **k: 0

    def mosaic(n):
        return Mosaic.from_api({"id": f"m{n}", "name": f"M {n}", "created_at": "2026-11-01T00:00:00Z"})

    imagery = Imagery(Api())
    imagery.set_view(sort=MOSAIC_SORTS[2])
    offset, limit, done = pending.pop()
    done([mosaic(n) for n in range(50)], 70, True)
    imagery.load_more_view()
    more = pending.pop()
    assert more[0] == 50
    imagery._load_view("refresh")                       # the 30-second poll of the listing comes now
    assert not pending                                  # …and waits
    more[2]([mosaic(n) for n in range(50, 70)], 70, False)
    assert len(imagery.view) == 70
    offset, limit, done = pending.pop()                 # then refreshes all that is shown
    assert offset == 0 and limit >= 70


# ---------- multi-source processings (white-maps-backend docs/multi-source-processing.md §§ 1, 2, 4, 7) ----------

def _two_source_wd():
    return dict(BUILDINGS, sources=[{"index": 1, "label": "After"}, {"index": 0, "label": "Before"}])


def test_wd_sources_are_parsed_and_sorted():
    model = Model.from_api(_two_source_wd())
    assert [(s.index, s.label) for s in model.sources] == [(0, "Before"), (1, "After")]
    assert model.source_count == 2


def test_wd_with_one_input_has_one_source_without_a_label():
    model = Model.from_api(dict(BUILDINGS, sources=[{"index": 0, "label": None}]))
    assert [(s.index, s.label) for s in model.sources] == [(0, None)] and model.source_count == 1
    assert Model.from_api(dict(BUILDINGS, sources=[{"index": 0, "label": ""}])).sources[0].label is None


@pytest.mark.parametrize("wd", [BUILDINGS, dict(BUILDINGS, sources=None), dict(BUILDINGS, sources=[]),
                                dict(BUILDINGS, sources="x"), dict(BUILDINGS, sources=["x", None])])
def test_wd_without_sources_counts_as_one(wd):
    model = Model.from_api(wd)
    assert model.source_count == 1 and [(s.index, s.label) for s in model.sources] == [(0, None)]


def _multi_processing_json():
    data = processing_json("p-multi", "OK", 100)
    data["rasterLayer"] = {"id": "r1", "tileUrl": "https://t.example/1/{z}/{x}/{y}",
                           "tileJsonUrl": "https://t.example/1"}
    data["sources"] = [
        {"index": 1, "label": "After", "sourceType": "userDefined", "dataProviderId": None, "dataProviderName": None,
         "rasterLayer": {"id": "r1", "tileUrl": "https://t.example/1/{z}/{x}/{y}",
                         "tileJsonUrl": "https://t.example/1"},
         "sourceParams": {"userDefined": {"sourceType": "xyz", "url": "https://x.example/{z}/{x}/{y}", "zoom": 17,
                                          "rasterLogin": "u", "rasterPassword": "p"}}},  # pragma: allowlist secret
        {"index": 0, "label": "Before", "sourceType": "dataProvider", "dataProviderId": "dp-1",
         "dataProviderName": "mapbox",
         "rasterLayer": {"id": "r0", "tileUrl": "https://t.example/0/{z}/{x}/{y}",
                         "tileJsonUrl": "https://t.example/0"},
         "sourceParams": {"dataProvider": {"providerName": "mapbox", "zoom": "18"}}}]
    return data


def test_processing_output_sources_are_parsed_in_index_order():
    processing = Processing.from_api(_multi_processing_json())
    assert processing.is_multi_source and [s.index for s in processing.sources] == [0, 1]
    first, second = processing.sources
    assert (first.label, first.source_type, first.data_provider_id, first.data_provider_name) == \
        ("Before", "dataProvider", "dp-1", "mapbox")
    assert (first.raster_id, first.raster_tile_url, first.raster_tilejson_url) == \
        ("r0", "https://t.example/0/{z}/{x}/{y}", "https://t.example/0")
    assert first.info.kind == "provider" and first.info.zoom == 18
    assert second.info.kind == "custom" and second.info.zoom == 17 and second.info.source_type == "XYZ"
    assert processing.source_list == processing.sources
    # the top-level fields stay as they were
    assert processing.source.kind == "provider" and processing.raster_tilejson_url == "https://t.example/1"
    assert "rasterLogin" not in repr(processing) and "p'" not in repr(second.info)


def test_change_detection_is_two_sources_older_first():
    """spec/002_G § Change detection: any two sources, whatever their labels."""
    data = _multi_processing_json()
    before, after = Processing.from_api(data).compared
    assert (before.index, after.index) == (0, 1) and (before.caption, after.caption) == ("Before", "After")
    # Esri Wayback: named by the capture date
    for source, day in ((data["sources"][1], "2013-10-14"), (data["sources"][0], "2026-03-01")):
        source["label"] = None
        source["sourceParams"] = {"imagerySearch": {"dataProvider": "esri_wayback", "imageIds": ["1"], "zoom": 17,
                                                    "acquisitionDate": day}}
    assert [source.caption for source in Processing.from_api(data).compared] == ["14 Oct 2013", "1 Mar 2026"]
    data["sources"][0]["sourceParams"]["imagerySearch"]["acquisitionDate"] = "no date"
    assert [source.caption for source in Processing.from_api(data).compared] == ["14 Oct 2013", "Image 2"]
    # the labels win over the order
    data["sources"][0]["label"], data["sources"][1]["label"] = "before", "after"
    assert [source.index for source in Processing.from_api(data).compared] == [1, 0]
    assert Processing.from_api(processing_json("p1", "OK", 100)).compared == []
    data["sources"].append(dict(data["sources"][0], index=2))
    assert Processing.from_api(data).compared == []


def test_processing_without_sources_counts_as_one():
    data = processing_json("p1", "OK", 100)
    data["rasterLayer"] = {"id": "r", "tileUrl": "https://t.example/{z}/{x}/{y}", "tileJsonUrl": "https://t.example/j"}
    processing = Processing.from_api(data)
    assert processing.sources == [] and not processing.is_multi_source
    (only,) = processing.source_list
    assert only.index == 0 and only.label is None and only.info == processing.source
    assert only.raster_tile_url == processing.raster_tile_url
    assert only.raster_tilejson_url == processing.raster_tilejson_url


def test_processing_sources_tolerate_nulls():
    data = processing_json("p1", "OK", 100)
    data["sources"] = [{"index": 0, "label": None, "rasterLayer": None, "sourceParams": None}, "x"]
    (only,) = Processing.from_api(data).sources
    assert only.raster_tile_url == "" and only.raster_id == "" and only.info.kind == "unknown"


def _source_draft(count=2, **kwargs):
    draft = _draft(zoom=19)
    wd = dict(BUILDINGS, sources=[{"index": i, "label": None} for i in range(count)])
    draft.model = Model.from_api(wd)
    other = ImageryChoice.from_provider(DataProvider.from_api(MAPBOX), 17)
    draft.extra_imagery = [other] * (count - 1)
    for key, value in kwargs.items():
        setattr(draft, key, value)
    return draft


def test_payload_of_one_source_has_source_params_only():
    params = _source_draft(1).payload("project-1")["params"]
    assert params == {"sourceParams": {"dataProvider": {"providerName": "mapbox", "zoom": "19"}}}


def test_payload_of_two_sources_has_sources_only_in_index_order():
    body = _source_draft(2).payload("project-1")
    assert body["params"] == {"sources": [{"dataProvider": {"providerName": "mapbox", "zoom": "19"}},
                                          {"dataProvider": {"providerName": "mapbox", "zoom": "17"}}]}
    assert "sourceParams" not in body["params"] and body["meta"]["source-app"] == "qgis"


def test_payload_of_two_sources_needs_both():
    draft = _source_draft(2, extra_imagery=[])
    with pytest.raises(ValueError):
        draft.payload("project-1")
    assert draft.source_choices()[1] is None


def test_payload_of_two_sources_takes_credentials_per_index():
    draft = _source_draft(2)
    draft.extra_imagery = [_tile_choice(zoom=17, login="u", password="p")]  # pragma: allowlist secret
    body = draft.payload("project-1", credentials={1: ("u", "p")})  # pragma: allowlist secret
    assert "rasterLogin" not in body["params"]["sources"][0].get("dataProvider", {})
    assert body["params"]["sources"][1]["userDefined"]["rasterLogin"] == "u"
    with pytest.raises(ValueError):
        draft.payload("project-1", credentials=("u", "p"))  # pragma: allowlist secret
    assert "rasterLogin" not in draft.payload("project-1")["params"]["sources"][1]["userDefined"]


def test_issues_name_the_missing_source():
    draft = _source_draft(3, extra_imagery=[_tile_choice(zoom=17)])
    project, status = Project.from_api(PROJECT), UserStatus.from_api(STATUS)
    texts = [i.text for i in draft.issues(project, status) if i.field == "imagery"]
    assert texts == ["Choose imagery for Image 3."]
    other = _tile_choice("https://other.example/{z}/{x}/{y}.png", zoom=17)
    assert _source_draft(3, extra_imagery=[_tile_choice(zoom=17), other]).issues(project, status) == []
    draft.imagery = None
    assert [i.text for i in draft.issues(project, status) if i.field == "imagery"] == \
        ["Choose imagery for Image 1.", "Choose imagery for Image 3."]
    one = _source_draft(1)
    one.imagery = None
    assert [i.text for i in one.issues(project, status) if i.field == "imagery"] == ["Choose imagery."]


def test_cost_details_parse_the_cost_by_source():
    from mapflow_next.core.models import CostDetails
    details = CostDetails.from_api({"dataCost": 120, "processingCost": 300,
                                    "dataCostBySource": [{"index": 0, "cost": 70}, {"index": 1, "cost": 50}]})
    assert details.data_cost_by_source == {0: 70, 1: 50} and details.total == 420
    one = CostDetails.from_api({"dataCost": 5, "processingCost": 1, "dataCostBySource": [{"index": 0, "cost": 5}]})
    assert one.data_cost_by_source == {0: 5}
    assert CostDetails.from_api({"dataCost": 5, "processingCost": 1}).data_cost_by_source == {}


@pytest.mark.parametrize("code,params,text", [
    ("SOURCE_COUNT_MISMATCH", {"expected": "2", "actual": "1"}, "This model needs 2 sources, the request has 1."),
    ("SOURCE_NOT_SUPPORTED", {"index": "1", "sourceType": "myImagery"},
     "Source 2 (myImagery) is not supported in a processing with several sources."),
    ("SOURCES_IDENTICAL", {"indexes": "0,1"},
     "Sources 1, 2 are the same. Choose a different imagery for each source.")])
def test_source_errors_have_a_text(code, params, text):
    assert describe(code, params, "server text") == text
    assert describe(code, None, "server text") == "server text"


def test_source_params_conflict_has_a_text():
    text = describe("SOURCE_PARAMS_CONFLICT", {}, "server text")
    assert text != "server text" and "`" not in text


# ---------- multi-source processings: the source UI (T20b) ----------

def _labelled_draft(labels, **kwargs):
    draft = _source_draft(len(labels), **kwargs)
    draft.model = Model.from_api(dict(BUILDINGS, sources=[{"index": i, "label": label}
                                                          for i, label in enumerate(labels)]))
    return draft


@pytest.mark.parametrize("labels,titles", [
    (["before", "after"], ["Before", "After"]),
    (["AFTER", "t_2020"], ["After", "T 2020"]),
    ([None, None], ["Image 1", "Image 2"]),
    ([None, "", "Third"], ["Image 1", "Image 2", "Third"]),
    ([None] * 4, ["Image 1", "Image 2", "Image 3", "Image 4"]),
])
def test_source_titles_follow_the_labels(labels, titles):
    model = _labelled_draft(labels).model
    assert [model.source_title(i) for i in range(model.source_count)] == titles
    assert [s.title for s in model.sources] == titles
    assert model.source_title(7) == "Image 8"


def test_before_after_models_say_so_before_the_run_form():
    from mapflow_next.core.models import BEFORE_AFTER_HINT, compares_before_after
    from mapflow_next.core.scenarios import account_scenario
    change = _labelled_draft(["before", "after"]).model
    assert change.sources_summary() == "2 images: Before, After" and compares_before_after(change.sources)
    card = account_scenario(change)
    assert card.images == "2 images" and card.best.startswith("2 images: Before, After, of the same")
    plain = _labelled_draft([None, None]).model
    assert plain.sources_summary() == "2 images: Image 1, Image 2" and not compares_before_after(plain.sources)
    one = Model.from_api(BUILDINGS)
    assert one.sources_summary() == "" and account_scenario(one).images == ""
    assert "earlier" in BEFORE_AFTER_HINT and "later" in BEFORE_AFTER_HINT


def test_fit_sources_removes_kinds_a_several_source_model_refuses():
    draft = _source_draft(2)
    draft.imagery = ImageryChoice.from_mosaic("m-1", "Drone")
    draft.extra_imagery = [ImageryChoice.from_catalog("i", "Maxar", 18, "Scene")]
    draft.fit_sources()
    assert draft.imagery is None and draft.extra_imagery == [None]
    draft.fit_sources()                                         # idempotent
    assert draft.imagery is None and draft.extra_imagery == [None]


def test_fit_sources_keeps_provider_and_tile_choices():
    draft = _source_draft(3)
    tile = _tile_choice(zoom=17)
    draft.extra_imagery = [tile, None]
    before = draft.imagery
    draft.fit_sources()
    assert draft.imagery is before and draft.extra_imagery == [tile, None]


def test_change_detection_takes_esri_wayback_only():
    """spec/002_G § Change detection: any model with exactly two sources, on two dates of Esri Wayback."""
    draft = _source_draft(2)
    assert draft.change_detection and not _source_draft(3).change_detection and not _source_draft(1).change_detection
    draft.extra_imagery = [_tile_choice(zoom=17)]
    draft.fit_sources()
    assert draft.imagery is None and draft.extra_imagery == [None]
    older, newer = _wayback_choice(48232, "2013-10-14"), _wayback_choice(10, "2024-05-01")
    draft.imagery, draft.extra_imagery = newer, [older]
    draft.fit_sources()
    assert draft.imagery is newer and draft.extra_imagery == [older]


def test_fit_sources_cuts_the_list_to_the_model():
    draft = _source_draft(3)
    draft.extra_imagery = [_tile_choice(zoom=17), _tile_choice(zoom=18, layer_id="l2")]
    draft.model = _labelled_draft([None, None]).model
    draft.fit_sources()
    assert len(draft.extra_imagery) == 1
    draft.model = Model.from_api(BUILDINGS)
    draft.fit_sources()
    assert draft.extra_imagery == [] and draft.source_choices() == [draft.imagery]


def test_fit_sources_keeps_the_kinds_for_one_source():
    draft = _source_draft(1)
    draft.imagery = ImageryChoice.from_mosaic("m-1", "Drone")
    draft.fit_sources()
    assert draft.imagery.kind == "my_imagery"


def test_set_source_and_source_by_index():
    draft = _source_draft(3, extra_imagery=[])
    tile = _tile_choice(zoom=17)
    draft.set_source(2, tile)
    assert draft.extra_imagery == [None, tile] and draft.source(2) is tile and draft.source(1) is None
    other = ImageryChoice.from_provider(DataProvider.from_api(MAPBOX), 18)
    draft.set_source(0, other)
    assert draft.imagery is other and draft.source(0) is other
    draft.set_source(5, tile)                                   # outside the model: ignored
    assert len(draft.extra_imagery) == 2 and draft.source(5) is None
    draft.set_source(1, None)
    assert draft.extra_imagery == [None, tile]


def test_same_source_by_the_contract():
    provider = DataProvider.from_api(MAPBOX)
    a, b = ImageryChoice.from_provider(provider, 17), ImageryChoice.from_provider(provider, 17)
    assert a.same_source(b) and not a.same_source(ImageryChoice.from_provider(provider, 18))
    tile = _tile_choice(zoom=17)
    assert tile.same_source(_tile_choice(zoom=17, layer_id="other"))
    assert tile.same_source(_tile_choice(zoom=18))              # the same address: the same source
    assert not tile.same_source(_tile_choice("https://other.example/{z}/{x}/{y}.png", zoom=17))
    assert not a.same_source(tile) and not tile.same_source(a)
    mosaic = ImageryChoice.from_mosaic("m", "A")
    assert not mosaic.same_source(mosaic)


def test_duplicate_sources_lists_the_pairs():
    provider = DataProvider.from_api(MAPBOX)
    same = ImageryChoice.from_provider(provider, 19)
    draft = _source_draft(3)
    draft.extra_imagery = [ImageryChoice.from_provider(provider, 17), same]
    assert draft.duplicate_sources() == [(0, 2)]
    draft.extra_imagery = [ImageryChoice.from_provider(provider, 17), ImageryChoice.from_provider(provider, 18)]
    assert draft.duplicate_sources() == []
    assert _source_draft(1).duplicate_sources() == []


def test_issues_of_a_several_source_draft():
    project, status = Project.from_api(PROJECT), UserStatus.from_api(STATUS)

    def texts(draft):
        return [i.text for i in draft.issues(project, status) if i.field == "imagery"]

    draft = _labelled_draft(["before", "middle", "after"], extra_imagery=[_tile_choice(zoom=17), None])
    draft.extra_imagery = [_tile_choice(zoom=17), _tile_choice("https://other.example/{z}/{x}/{y}.png", zoom=17)]
    assert texts(draft) == []
    draft.extra_imagery[1] = ImageryChoice.from_mosaic("m", "A")
    assert texts(draft) == ["After: Choose a data provider or a QGIS tile layer."]
    draft.extra_imagery[1] = ImageryChoice.from_provider(DataProvider.from_api(MAPBOX), 19)
    assert texts(draft) == ["Before and After are the same imagery. Choose a different one for each image."]
    draft.extra_imagery[1] = None
    assert texts(draft) == ["Choose imagery for After."]
    # change detection: two dates of Esri Wayback
    pair = _labelled_draft(["image1", "image2"])
    assert texts(pair) == ["Choose two dates of Esri Wayback."]
    pair.imagery, pair.extra_imagery = _wayback_choice(1, "2020-01-01"), [_wayback_choice(2, "2020-01-01")]
    assert texts(pair) == ["Both images are of one date. Choose two different dates."]
    pair.extra_imagery = [_wayback_choice(2, "2021-06-30")]
    assert texts(pair) == []
    # nothing of this for one source
    one = _source_draft(1)
    one.imagery = ImageryChoice.from_mosaic("m", "A")
    assert texts(one) == []


def test_min_order_of_a_several_source_draft_takes_the_largest_provider_minimum():
    small = DataProvider.from_api(MAPBOX)
    draft = _source_draft(2)
    big = DataProvider.from_api(MAPBOX)
    big.min_area_km2 = 5.0
    big.name = "big"
    small.min_area_km2 = 2.0
    draft.imagery = ImageryChoice.from_provider(small, 19)
    draft.extra_imagery = [ImageryChoice.from_provider(big, 17)]
    assert draft.min_order() == (5.0, big.display_name)


def test_estimate_of_a_several_source_draft_sums_the_imagery():
    draft = _source_draft(2)
    one = draft.estimate().imagery_price
    prices = [c.price_per_km2 for c in draft.source_choices()]
    assert one == sum(prices)
    draft.extra_imagery = [_tile_choice(zoom=17)]
    assert draft.estimate().imagery_price is None
    draft.extra_imagery = [None]
    assert draft.estimate().imagery_price is None
    single = _source_draft(1)
    assert single.estimate().imagery_price == single.imagery.price_per_km2


def test_request_from_the_dialog_state_for_one_source():
    draft = _source_draft(1)
    draft.set_source(0, ImageryChoice.from_provider(DataProvider.from_api(MAPBOX), 18))
    body = draft.payload("project-1")
    assert body["params"] == {"sourceParams": {"dataProvider": {"providerName": "mapbox", "zoom": "18"}}}
    assert body["meta"]["source"] == "mapbox"


def test_request_from_the_dialog_state_for_two_sources():
    draft = _source_draft(2, extra_imagery=[])
    draft.set_source(1, ImageryChoice.from_provider(DataProvider.from_api(MAPBOX), 17))
    draft.set_source(0, ImageryChoice.from_provider(DataProvider.from_api(MAPBOX), 18))
    params = draft.payload("project-1")["params"]
    assert list(params) == ["sources"]
    assert [item["dataProvider"]["zoom"] for item in params["sources"]] == ["18", "17"]
    draft.set_source(1, _tile_choice(zoom=16, login="u", password="p"))  # pragma: allowlist secret
    body = draft.payload("project-1", credentials={1: ("u", "p")})  # pragma: allowlist secret
    assert [list(item) for item in body["params"]["sources"]] == [["dataProvider"], ["userDefined"]]
    assert body["params"]["sources"][1]["userDefined"]["zoom"] == 16 and "sourceParams" not in body["params"]


def test_cost_lines_by_source():
    from mapflow_next.core.formatting import cost_lines_by_source
    from mapflow_next.core.models import CostDetails
    details = CostDetails.from_api({"dataCost": 120, "processingCost": 300,
                                    "dataCostBySource": [{"index": 0, "cost": 70}, {"index": 1, "cost": 50}]})
    assert cost_lines_by_source(["before", "after"], details) == \
        ["before: 70 credits", "after: 50 credits", "Processing: 300 credits"]
    assert cost_lines_by_source(["Image 1", "Image 2", "Image 3"], details)[2] == "Image 3: 0 credits"
    big = CostDetails(data_cost=1200, processing_cost=3000, data_cost_by_source={0: 1200})
    assert cost_lines_by_source(["a"], big) == ["a: 1,200 credits", "Processing: 3,000 credits"]


# ---------- Esri Wayback (spec/002_G_esri_wayback.md) ----------

def _releases():
    from mapflow_next.core.wayback import Release
    return [Release(n, f"2025-0{9 - i}-01", f"World_Imagery_Metadata_2025_r0{9 - i}")
            for i, n in enumerate((95, 94, 93, 92, 91))]


def test_wayback_release_list_from_the_capabilities():
    """§ The hosts: releases newest first from WMTSCapabilities.xml, each with its metadata service; a layer with no
    release number is left out."""
    from mapflow_next.core.wayback import parse_releases
    from .fixtures import WAYBACK_CAPABILITIES
    releases = parse_releases(WAYBACK_CAPABILITIES)
    assert [(r.number, r.released) for r in releases] == \
        [(22252, "2025-03-20"), (48232, "2018-06-27"), (10, "2014-02-20")]
    assert releases[1].metadata_service == "World_Imagery_Metadata_2018_r08"
    assert releases[0].tile_url.endswith("/MapServer/tile/22252/{z}/{y}/{x}")
    assert parse_releases("") == [] and parse_releases("<html>Bad gateway</html>") == []


def test_wayback_addresses():
    """§ The hosts: the tile of a point, the metadata layer of a zoom, the relay's path is Esri's."""
    from mapflow_next.core.wayback import metadata_layer, metadata_url, point_query, tile_of, tilemap_url
    assert tile_of(-90, 45, 1) == (0, 0) and tile_of(10, -10, 1) == (1, 1)
    assert [metadata_layer(z) for z in (23, 19, 17, 10, 5)] == [0, 4, 6, 13, 13]
    release = _releases()[0]
    assert metadata_url("https://app.mapflow.ai/api/wayback-metadata/", release, 17) == \
        "https://app.mapflow.ai/api/wayback-metadata/World_Imagery_Metadata_2025_r09/MapServer/6/query"
    assert tilemap_url("wayback-a", 95, 17, 1, 2).startswith("https://wayback-a.maptiles.arcgis.com/")
    assert point_query(37.5, 55.7)["geometry"] == '{"spatialReference":{"wkid":4326},"x":37.5,"y":55.7}'
    assert Config("production", "x").wayback_relay_url == "https://app.mapflow.ai/api/wayback-metadata"
    assert Config("production", "x", domain="mapflow.ru").wayback_relay_url == \
        "https://app.mapflow.ru/api/wayback-metadata"


def test_wayback_chain_follows_the_changes_of_the_tile():
    """§ Finding the images, 2: `select` names the release where the tile last changed, the chain goes on from the
    one older; one tile size is one image, the oldest release of it is kept; no tile ends the chain."""
    from mapflow_next.core.wayback import Chain
    chain = Chain(_releases())
    assert chain.asking.number == 95
    assert chain.answered({"data": [1], "select": [94], "size": [700]}).number == 94
    assert chain.asking.number == 93
    assert chain.answered({"data": [1], "select": [93], "size": [500]}).number == 93
    assert chain.answered({"data": [1], "select": [92], "size": [500]}).number == 92   # the same image, older
    assert [r.number for r in chain.found] == [94, 92]
    assert chain.answered({"data": [0]}) is None and chain.ended and not chain.failed_all
    assert chain.asking is None


def test_wayback_chain_skips_a_silent_release_and_gives_up_on_a_silent_esri():
    """§ Finding the images, 2: a release that never answers is skipped; two in a row with nothing heard from Esri
    is Esri unavailable, not "no images"."""
    from mapflow_next.core.wayback import Chain
    chain = Chain(_releases())
    chain.failed(heard=False)
    assert chain.asking.number == 94 and not chain.ended
    chain.failed(heard=False)
    assert chain.ended and chain.unavailable and chain.failed_all
    heard = Chain(_releases())
    heard.failed(heard=True)                    # Esri answered, with an error: it is there
    heard.failed(heard=False)
    assert not heard.ended and heard.asking.number == 93
    heard.answered({"data": [1], "select": [93]})
    for _ in range(2):
        heard.failed(heard=False)
    assert heard.ended and not heard.unavailable and not heard.failed_all


def test_wayback_images_one_per_date_with_the_less_detail_mark():
    """§ Finding the images, 3–4 and 7: releases of one date are one image, the newest; an image the model's zoom
    lacks goes on the search zoom, marked; while the model's zoom is unknown nothing is marked."""
    from mapflow_next.core.wayback import Capture, images_of
    found = _releases()[:4]                     # 95, 94, 93, 92
    captures = {95: Capture("2025-03-20", 0.3, "Maxar"), 94: Capture("2025-03-20", 0.3, "Maxar"),
                93: Capture("2018-05-01", 0.5, "Vivid"), 92: None}
    images = images_of(found, captures, {95, 94}, 19, 17)
    assert [(i.release, i.captured, i.zoom, i.less_detail) for i in images] == \
        [(95, "2025-03-20", 19, False), (93, "2018-05-01", 17, True)]
    assert not any(i.less_detail for i in images_of(found, captures, None, 19, 17))
    # Only the older release of a date is on the model's zoom: that one goes, on that zoom
    older_only = images_of(found, captures, {94}, 19, 17)
    assert (older_only[0].release, older_only[0].zoom, older_only[0].less_detail) == (94, 19, False)


def test_wayback_zoom_of_a_model():
    """§ Zoom: the recommended max zoom, else 18, within the required range; the search zoom is at most 17."""
    from mapflow_next.core.wayback import model_zoom, search_zoom

    def xyz(**rules):
        return {"sources": {"xyz": rules}}
    assert model_zoom(xyz(recommended={"min_zoom": 18, "max_zoom": 19})) == 19
    assert model_zoom(None) == 18 and model_zoom({}) == 18
    assert model_zoom(xyz(required={"min_zoom": 14, "max_zoom": 15})) == 15        # General change detection 14zoom
    assert model_zoom(xyz(required={"min_zoom": 19, "max_zoom": 21})) == 19        # Aero
    assert [search_zoom(z) for z in (15, 17, 19)] == [15, 17, 17]


def test_wayback_one_place():
    """§ One place: a part more than 10 km from the search point is another place (Moscow and Munich, 22 Dec)."""
    from mapflow_next.core.wayback import far_parts
    moscow, munich = (37.64, 55.70, 37.66, 55.71), (11.57, 48.13, 11.59, 48.14)
    assert far_parts(37.65, 55.705, [moscow]) is None
    place, km = far_parts(37.65, 55.705, [munich, moscow])
    assert place == 1 and 1900 < km < 2000
    near = (37.69, 55.70, 37.70, 55.71)                 # ~2.6 km east
    assert far_parts(37.65, 55.705, [moscow, near]) is None
    assert far_parts(37.65, 55.705, [moscow, (37.84, 55.70, 37.85, 55.71)])[1] == 12


def test_wayback_dates_sent_with_the_run():
    """§ The date sent with the run: the earliest date for the older image, the latest for the newer; one image only
    with one date; a touch of the edge is no date."""
    from mapflow_next.core.wayback import AreaDate, area_dates, pair_dates, single_date
    dates = area_dates([("2013-10-14", 30.0), ("2012-08-01", 69.95), ("2013-10-14", 0.0), ("2011-01-01", 0.05)], 100)
    assert [(d.date, round(d.share, 4)) for d in dates] == \
        [("2011-01-01", 0.0005), ("2012-08-01", 0.6995), ("2013-10-14", 0.3)]
    newer = [AreaDate("2025-03-20", 0.6), AreaDate("2025-04-02", 0.4)]
    assert pair_dates(dates, newer) == ("2012-08-01", "2025-04-02")
    assert pair_dates(None, []) == (None, None)
    assert single_date(newer) is None and single_date([AreaDate("2025-03-20", 1.0)]) == "2025-03-20"
    assert single_date(dates[:1] + [AreaDate("2024-01-01", 1.0)]) == "2024-01-01"
    assert area_dates([("2020-01-01", 5.0)], 0) == [AreaDate("2020-01-01", 0.0)]


def test_wayback_default_choice_and_one_zoom():
    """§ Change detection: the newest image and the oldest in full detail; both go on the lower zoom. § One image:
    the newest in full detail."""
    from mapflow_next.core.wayback import WaybackImage, default_pair, default_single, same_zoom, source_params

    def image(release, day, less=False):
        return WaybackImage(release, day, 0.3, "Maxar", 17 if less else 19, less)
    images = [image(1, "2025-03-20"), image(2, "2011-01-01", less=True), image(3, "2013-10-14"),
              image(4, "2018-06-01")]
    older, newer = default_pair(images)
    assert (older.release, newer.release) == (3, 1)
    assert default_pair(images[:1]) is None and default_single([]) is None
    assert default_pair([image(1, "2025-03-20"), image(2, "2011-01-01", less=True)])[0].release == 2
    assert default_single([image(5, "2026-01-01", less=True), image(1, "2025-03-20")]).release == 1
    assert [i.zoom for i in same_zoom([images[1], images[0]])] == [17, 17]
    assert source_params(same_zoom([images[1], images[0]])[1], "2025-03-20") == {"imagerySearch": {
        "dataProvider": "esri_wayback", "imageIds": ["1"], "zoom": 17, "acquisitionDate": "2025-03-20"}}
    assert "acquisitionDate" not in source_params(images[0])["imagerySearch"]


def test_wayback_metadata_answers():
    """Esri's answers: the point's date, resolution and provider; Esri's own error; footprints with their holes;
    dates before 1970."""
    from mapflow_next.core.wayback import EsriError, capture_date, footprints, read_capture
    capture = read_capture({"features": [{"attributes": {"SRC_DATE2": 1381708800000, "SAMP_RES": 0.5,
                                                         "NICE_DESC": "Maxar"}}]})
    assert (capture.date, capture.resolution, capture.provider) == ("2013-10-14", 0.5, "Maxar")
    assert read_capture({"features": []}) is None and read_capture({"features": [{"attributes": {}}]}) is None
    with pytest.raises(EsriError):
        read_capture({"error": {"code": 500, "message": "Unable to complete operation."}})
    with pytest.raises(EsriError):
        footprints("<html>")
    clockwise = [[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]
    found = footprints({"features": [{"attributes": {"SRC_DATE2": 0},
                                      "geometry": {"rings": [clockwise, clockwise[::-1], [[0, 0], [1, 1]]]}}]})
    assert found == [("1970-01-01", [(clockwise, True), (clockwise[::-1], False)])]
    assert capture_date(-86400000) == "1969-12-31"


def test_wayback_shares_of_the_area():
    """§ The date sent with the run: each date's share of the area, holes taken out."""
    from mapflow_next.qgis_bridge.wayback import date_shares, part_bboxes, search_point
    area = {"type": "Polygon", "coordinates": [[[0, 0], [0.01, 0], [0.01, 0.01], [0, 0.01], [0, 0]]]}
    left = [[-1, -1], [-1, 1], [0.005, 1], [0.005, -1], [-1, -1]]          # clockwise: an outer ring
    hole = [[0.001, 0.001], [0.002, 0.001], [0.002, 0.002], [0.001, 0.002], [0.001, 0.001]]
    whole = [[-1, -1], [-1, 1], [1, 1], [1, -1], [-1, -1]]
    answer = {"features": [{"attributes": {"SRC_DATE2": 1381708800000}, "geometry": {"rings": [left, hole]}},
                           {"attributes": {"SRC_DATE2": 1742428800000}, "geometry": {"rings": [whole]}}]}
    shares = date_shares(answer, area)
    assert [d.date for d in shares] == ["2013-10-14", "2025-03-20"]
    assert abs(shares[0].share - 0.49) < 0.005 and abs(shares[1].share - 1) < 0.001
    lon, lat = search_point(area)
    assert 0 < lon < 0.01 and 0 < lat < 0.01
    two = {"type": "MultiPolygon", "coordinates": [area["coordinates"], [[[1, 1], [1.1, 1], [1.1, 1.1], [1, 1]]]]}
    assert len(part_bboxes(two)) == 2


class _WaybackApi:
    """Records each request and answers when the test says so; an abort drops it, as Http's does."""

    def __init__(self):
        self.calls, self.aborted, self._ids = [], [], 0

    def _call(self, kind, args, done, failed):
        self._ids += 1
        self.calls.append({"id": self._ids, "kind": kind, "args": args, "done": done, "failed": failed})
        return self._ids

    def releases(self, done, failed):
        return self._call("releases", (), done, failed)

    def tilemap(self, attempt, release, zoom, row, column, done, failed):
        return self._call("tilemap", (attempt, release, zoom), done, failed)

    def capture(self, release, zoom, longitude, latitude, done, failed):
        return self._call("capture", (release.number, zoom), done, failed)

    def area_captures(self, release, zoom, rings, done, failed):
        return self._call("area", (release.number, zoom), done, failed)

    def abort(self, request_id):
        self.aborted.append(request_id)
        self.calls = [c for c in self.calls if c["id"] != request_id]

    def take(self, kind, **match):
        call = next(c for c in self.calls if c["kind"] == kind and all(
            c["args"][{"attempt": 0, "release": 1, "zoom": 2}[k] if kind == "tilemap" else
                      {"release": 0, "zoom": 1}[k]] == v for k, v in match.items()))
        self.calls.remove(call)
        return call

    def pending(self, kind):
        return [c for c in self.calls if c["kind"] == kind]


def _timeout(status=None):
    from mapflow_next.api.http import ApiError
    return ApiError("timeout" if status is None else "server", "no", status)


def _wayback(zoom=19):
    from mapflow_next.services.wayback import Wayback
    api = _WaybackApi()
    wayback = Wayback(api)
    clock = [1000.0]
    wayback.now = lambda: clock[0]
    wayback.search(37.65, 55.705, zoom)
    api.take("releases")["done"](_releases())
    return wayback, api, clock


def _capture(day):
    from mapflow_next.core.wayback import capture_date
    from datetime import date
    ms = (date.fromisoformat(day) - date(1970, 1, 1)).days * 86400000
    assert capture_date(ms) == day
    return {"features": [{"attributes": {"SRC_DATE2": ms, "SAMP_RES": 0.3, "NICE_DESC": "Maxar"}}]}


def test_wayback_search_finds_dated_images_on_two_zooms():
    """§ Finding the images: two chains for a z19 model, a date asked as soon as its release is found, the less
    detail mark once the z19 chain has ended, and the search over once the dates are in."""
    wayback, api, clock = _wayback(19)
    assert sorted(c["args"][2] for c in api.pending("tilemap")) == [17, 19]
    assert wayback.searching and wayback.images == []
    api.take("tilemap", zoom=17)["done"]({"data": [1], "select": [94], "size": [700]})
    assert [c["args"] for c in api.pending("capture")] == [(94, 17)]           # before the chain ends
    api.take("tilemap", zoom=17, release=93)["done"]({"data": [1], "select": [92], "size": [300]})
    api.take("tilemap", zoom=17, release=91)["done"]({"data": [0]})
    api.take("tilemap", zoom=19, release=95)["done"]({"data": [1], "select": [94]})
    api.take("tilemap", zoom=19, release=93)["done"]({"data": [0]})
    api.take("capture", release=94)["done"](_capture("2025-03-20"))
    assert [(i.release, i.less_detail) for i in wayback.images] == [(94, False)]
    assert wayback.searching                                                    # 92's date is still coming
    api.take("capture", release=92)["done"](_capture("2013-10-14"))
    assert [(i.release, i.zoom, i.less_detail) for i in wayback.images] == [(94, 19, False), (92, 17, True)]
    assert not wayback.searching and wayback.error == ""


def test_wayback_search_ends_after_a_quiet_wait_and_late_dates_still_come():
    """§ Finding the images, 5: 15 s without an answer from Esri and the search is over; a date that comes later
    still adds its image."""
    wayback, api, clock = _wayback(17)
    api.take("tilemap")["done"]({"data": [1], "select": [95], "size": [1]})
    api.take("tilemap")["done"]({"data": [1], "select": [94], "size": [2]})
    api.take("tilemap")["done"]({"data": [0]})
    api.take("capture", release=95)["done"](_capture("2025-03-20"))
    assert wayback.searching
    clock[0] += 16
    assert not wayback.searching and len(wayback.images) == 1
    api.take("capture", release=94)["done"](_capture("2024-01-02"))
    assert [i.captured for i in wayback.images] == ["2025-03-20", "2024-01-02"]


def test_wayback_tilemap_tries_the_other_hosts_and_esri_silence_is_an_error():
    """§ Finding the images, 2: 3 tries on the 3 hosts per release; two silent releases and Esri is not answering,
    with Try again that starts over."""
    from mapflow_next.services.wayback import UNAVAILABLE
    wayback, api, clock = _wayback(17)
    for release in (95, 94):
        for attempt in range(3):
            api.take("tilemap", release=release, attempt=attempt)["failed"](_timeout())
    assert wayback.error == UNAVAILABLE and not wayback.searching and not api.pending("tilemap")
    wayback.retry()
    assert wayback.error == "" and api.take("tilemap", release=95, attempt=0)


def test_wayback_chain_skips_a_release_that_failed_with_an_answer():
    wayback, api, clock = _wayback(17)
    for attempt in range(3):
        api.take("tilemap", release=95, attempt=attempt)["failed"](_timeout(status=502))
    api.take("tilemap", release=94)["done"]({"data": [1], "select": [94]})
    assert wayback.error == "" and api.pending("capture")


def test_wayback_release_list_failure_and_retry():
    """§ Finding the images, 6: the release list has 3 tries, then the error; Try again asks again."""
    from mapflow_next.services.wayback import UNAVAILABLE, Wayback
    api = _WaybackApi()
    wayback = Wayback(api)
    wayback.search(37.65, 55.705, 18)
    for _ in range(3):
        api.take("releases")["failed"](_timeout())
    assert wayback.error == UNAVAILABLE and not api.pending("releases")
    wayback.retry()
    api.take("releases")["done"](_releases())
    assert wayback.error == "" and len(api.pending("tilemap")) == 2


def test_wayback_metadata_queue_six_at_a_time_and_the_run_date_first():
    """§ Finding the images, 4 and § The date sent with the run: at most 6 metadata queries at a time; the area's
    dates, which Run waits for, go ahead of the queue; a failed one is tried twice more in its slot."""
    from mapflow_next.core.wayback import Release
    releases = [Release(100 - i, f"2025-01-{i + 1:02d}", f"S{i}") for i in range(9)]
    from mapflow_next.services.wayback import Wayback
    api = _WaybackApi()
    wayback = Wayback(api)
    wayback.search(37.65, 55.705, 17)
    api.take("releases")["done"](releases)
    for i in range(8):
        api.take("tilemap")["done"]({"data": [1], "select": [100 - i], "size": [i + 1]})
    assert len(api.pending("capture")) == 6
    area = {"type": "Polygon", "coordinates": [[[37.6, 55.7], [37.7, 55.7], [37.7, 55.8], [37.6, 55.7]]]}
    wayback.ask_area_dates(100, 17, area)
    assert wayback.area_dates_pending(100, 17, area) and not api.pending("area")
    api.take("capture", release=100)["done"](_capture("2025-01-01"))
    assert len(api.pending("area")) == 1 and len(api.pending("capture")) == 5          # the area went first
    for _ in range(2):
        api.take("area")["failed"](_timeout())
    assert len(api.pending("area")) == 1                                                # the third try
    api.take("area")["done"]({"features": [{"attributes": {"SRC_DATE2": 0},
                                            "geometry": {"rings": [[[30, 50], [30, 60], [40, 60], [40, 50],
                                                                    [30, 50]]]}}]})
    assert [d.date for d in wayback.area_dates(100, 17, area)] == ["1970-01-01"]
    assert not wayback.area_dates_pending(100, 17, area)
    assert len(api.pending("capture")) == 6                                             # the 7th went on


def test_wayback_area_dates_failure_and_retry():
    wayback, api, clock = _wayback(17)
    area = {"type": "Polygon", "coordinates": [[[37.6, 55.7], [37.7, 55.7], [37.7, 55.8], [37.6, 55.7]]]}
    wayback.ask_area_dates(95, 17, area)
    for _ in range(3):
        api.take("area")["failed"](_timeout())
    assert wayback.area_dates_failed(95, 17, area) and wayback.area_dates(95, 17, area) is None
    wayback.retry_area_dates()
    assert wayback.area_dates_pending(95, 17, area) and not wayback.area_dates_failed(95, 17, area)
    wayback.ask_area_dates(12345, 17, area)                     # a release Esri does not list
    assert wayback.area_dates_failed(12345, 17, area)


def test_wayback_new_point_stops_the_old_chains_and_stop_ends_everything():
    wayback, api, clock = _wayback(19)
    old = [c["id"] for c in api.pending("tilemap")]
    wayback.search(11.58, 48.135, 19)
    assert sorted(api.aborted) == sorted(old) and len(api.pending("tilemap")) == 2
    wayback.search(11.58, 48.135, 19)                           # the same search: nothing new
    assert len(api.pending("tilemap")) == 2
    wayback.stop()
    assert not api.calls


# ---------- Esri Wayback in the run form (spec/002_G § The source, § One image, § Change detection) ----------

def _wayback_choice(release, captured, zoom=18, date=None, less_detail=False):
    from mapflow_next.core.wayback import WaybackImage
    return ImageryChoice.from_wayback(WaybackImage(release, captured, 0.3, "Maxar", zoom, less_detail), date)


def test_wayback_choice_sends_one_release_by_imagery_search():
    choice = _wayback_choice(48232, "2013-10-14", zoom=17, date="2013-10-12")
    assert choice.source_params() == {"imagerySearch": {"dataProvider": "esri_wayback", "imageIds": ["48232"],
                                                        "zoom": 17, "acquisitionDate": "2013-10-12"}}
    assert "acquisitionDate" not in _wayback_choice(48232, "2013-10-14").source_params()["imagerySearch"]
    assert choice.price_per_km2 == 0.0 and choice.source_name == "Esri Wayback"
    assert choice.label == "Esri Wayback · 14 Oct 2013 · zoom 17" and choice.allowed_with_several_sources
    # the date sent changes no price: the cost is not asked again for it
    assert choice.identity == _wayback_choice(48232, "2013-10-14", zoom=17).identity
    assert choice.identity != _wayback_choice(48233, "2013-10-14", zoom=17).identity
    from mapflow_next.core.draft import processing_meta
    assert processing_meta(choice)["source"] == "esri wayback"
    empty = ImageryChoice.from_wayback(None)
    assert empty.kind == "wayback" and empty.wayback is None
    with pytest.raises(ValueError):
        empty.source_params()


def test_wayback_one_image_waits_for_a_date():
    project, status = Project.from_api(PROJECT), UserStatus.from_api(STATUS)
    draft = _source_draft(1)
    draft.imagery = ImageryChoice.from_wayback(None)
    assert [i.text for i in draft.issues(project, status) if i.field == "imagery"] == ["Choose a date of Esri Wayback."]
    draft.imagery = _wayback_choice(48232, "2013-10-14")
    assert [i for i in draft.issues(project, status) if i.field == "imagery"] == []
    assert draft.payload("project-1")["params"]["sourceParams"]["imagerySearch"]["imageIds"] == ["48232"]
    assert draft.estimate().imagery_price == 0.0


def test_wayback_pair_goes_older_first_on_one_zoom():
    from mapflow_next.core.draft import ordered_pair
    newer = _wayback_choice(10, "2024-05-01", zoom=19, date="2024-05-03")
    older = _wayback_choice(48232, "2013-10-14", zoom=17, date="2013-10-12", less_detail=True)
    first, second = ordered_pair(newer, older)
    assert (first.wayback.release, second.wayback.release) == (48232, 10)
    assert first.zoom == second.zoom == 17 and first.wayback.zoom == second.wayback.zoom == 17
    assert (first.acquisition_date, second.acquisition_date) == ("2013-10-12", "2024-05-03")
    draft = _source_draft(2)
    draft.imagery, draft.extra_imagery = first, [second]
    sources = draft.payload("project-1")["params"]["sources"]
    assert [s["imagerySearch"]["imageIds"] for s in sources] == [["48232"], ["10"]]
    assert {s["imagerySearch"]["zoom"] for s in sources} == {17}


def test_wayback_day_text():
    from mapflow_next.core.wayback import day_text
    assert day_text("2013-10-04") == "4 Oct 2013" and day_text("") == "" and day_text(None) == ""
    assert day_text("not a date") == ""


def test_wayback_model_zoom_on_the_model():
    model = Model.from_api(dict(BUILDINGS, requirements={"sources": {"xyz": {"required": {"min_zoom": 14,
                                                                                          "max_zoom": 15}}}}))
    assert model.wayback_zoom == 15 and Model.from_api(BUILDINGS).wayback_zoom == 18


def test_wayback_processing_card_names_the_image_by_its_date():
    """§ The processing card: "14 Oct 2013 · Esri Wayback, zoom 19", for one image and for each of two."""
    from mapflow_next.core.models import SourceInfo
    from mapflow_next.ui.processings_page import source_info_text, source_lines
    params = {"sourceParams": {"imagerySearch": {"dataProvider": "esri_wayback", "imageIds": ["48232"], "zoom": 19,
                                                 "acquisitionDate": "2013-10-14"}}}
    info = SourceInfo.from_params(params)
    assert info.is_wayback and source_info_text(info, {}, {}) == "14 Oct 2013 · Esri Wayback, zoom 19"
    undated = SourceInfo.from_params({"sourceParams": {"imagerySearch": {"dataProvider": "esri_wayback",
                                                                         "imageIds": ["1"], "zoom": 17}}})
    assert source_info_text(undated, {}, {}) == "Esri Wayback, zoom 17"
    assert not SourceInfo.from_params({"sourceParams": {"imagerySearch": {"dataProvider": "maxar",
                                                                          "imageIds": ["x"]}}}).is_wayback
    data = processing_json("cd", "OK", 100)
    data["sources"] = [
        {"index": index, "label": f"image{index + 1}", "sourceParams": {"imagerySearch": {
            "dataProvider": "esri_wayback", "imageIds": [release], "zoom": 17, "acquisitionDate": day}}}
        for index, (release, day) in enumerate((("48232", "2013-10-14"), ("10", "2024-05-03")))]
    processing = Processing.from_api(data)
    assert processing.is_multi_source
    assert source_lines(processing, {}, {}) == ["14 Oct 2013 · Esri Wayback, zoom 17",
                                                "3 May 2024 · Esri Wayback, zoom 17"]


def test_wayback_found_images_without_any_date_is_an_error_not_none():
    """§ Errors: Esri finds images but sends none of their dates: a message with Try again, not "no images"."""
    from mapflow_next.services.wayback import NO_DATES
    from mapflow_next.config import WAYBACK_METADATA_RETRIES
    wayback, api, _clock = _wayback(17)
    api.take("tilemap")["done"]({"data": [1], "select": [95], "size": [1]})
    api.take("tilemap")["done"]({"data": [0]})
    for _ in range(WAYBACK_METADATA_RETRIES + 1):
        api.take("capture", release=95)["failed"](_timeout())
    assert wayback.images == [] and not wayback.searching and wayback.error == NO_DATES
    wayback.retry()
    assert wayback.error == "" and api.pending("capture")


# ---------- the timeline of Esri Wayback's dates (spec/002_G § Change detection) ----------

TIMELINE_DAYS = ["2025-03-20", "2013-10-14", "2019-06-30", "2019-07-04"]


def test_timeline_scale_is_whole_years_and_goes_both_ways():
    from datetime import date
    from mapflow_next.core.timeline import day_number, scale_of
    scale = scale_of(TIMELINE_DAYS)
    assert (scale.first_year, scale.end_year) == (2013, 2026)
    assert scale.share(date(2013, 1, 1).toordinal()) == 0 and scale.share(date(2026, 1, 1).toordinal()) == 1
    for day in TIMELINE_DAYS:
        assert round(scale.number_at(scale.share(day_number(day)))) == day_number(day)
    assert scale.share(0) == 0 and scale.number_at(2) == date(2026, 1, 1).toordinal()     # off the ends: the end
    one = scale_of(["2020-02-29"])                                  # one date, or one year, still has a scale
    assert (one.first_year, one.end_year) == (2020, 2021)
    empty = scale_of([""], today=date(2026, 12, 30))                # an image of Run again without a date
    assert (empty.first_year, empty.end_year) == (2014, 2027)


@pytest.mark.parametrize("width, step", [(900, 1), (400, 2), (160, 5), (20, 20)])
def test_timeline_year_labels_have_room(width, step):
    from mapflow_next.core.timeline import MAX_YEARS, scale_of
    years = scale_of(["2013-01-01", "2026-01-01"]).years(width, 40)
    assert [year for year, _ in years] == list(range(2013, 2027, step)) and len(years) <= MAX_YEARS
    xs = [share * width for _, share in years]
    assert all(b - a >= 39 for a, b in zip(xs, xs[1:]))


def test_timeline_year_labels_are_not_more_than_the_most():
    from mapflow_next.core.timeline import MAX_YEARS, scale_of
    assert len(scale_of(["1999-01-01", "2026-01-01"]).years(5000, 10)) <= MAX_YEARS


def test_timeline_labels_of_the_chosen_dates_always_fit():
    from mapflow_next.core.timeline import fit_labels
    crowded = [(100, 60, False), (102, 60, True), (104, 60, False), (106, 60, True), (300, 60, False)]
    placed = fit_labels(crowded, 400)
    assert {1, 3} <= set(placed) and placed[1][0] != placed[3][0]       # one above the line, one below
    assert 4 in placed and 0 not in placed and 2 not in placed          # no room: left out
    edges = fit_labels([(0, 60, True), (400, 60, True)], 400)
    assert edges[0][1] == 0 and edges[1][1] == 340                      # kept inside the scale


def test_timeline_click_replaces_the_nearer_date_and_never_clears_one():
    from mapflow_next.core.timeline import after_click
    pair = ("2013-10-14", "2025-03-20")
    assert after_click(pair, "2015-01-01") == ("2015-01-01", "2025-03-20")
    assert after_click(pair, "2024-01-01") == ("2013-10-14", "2024-01-01")
    assert after_click(pair, "2010-01-01") == ("2010-01-01", "2025-03-20")
    assert after_click(pair, "2026-01-01") == ("2013-10-14", "2026-01-01")
    assert after_click(("2020-01-01", "2020-01-05"), "2020-01-03") == ("2020-01-01", "2020-01-03")   # a tie
    assert after_click(pair, pair[0]) is None and after_click(pair, pair[1]) is None
    assert after_click((), "2019-06-30") == ("2019-06-30",) and after_click(("2019-06-30",), "2019-06-30") is None
    assert after_click(("2019-06-30",), "2013-10-14") == ("2013-10-14", "2019-06-30")


def test_timeline_dragged_date_snaps_and_never_reaches_the_other():
    from mapflow_next.core.timeline import NEWER, OLDER, day_number, nearest
    assert nearest(TIMELINE_DAYS, day_number("2019-07-03"), OLDER, "2025-03-20") == "2019-07-04"
    assert nearest(TIMELINE_DAYS, day_number("2026-01-01"), OLDER, "2025-03-20") == "2019-07-04"
    assert nearest(TIMELINE_DAYS, day_number("2010-01-01"), NEWER, "2013-10-14") == "2019-06-30"
    assert nearest(["2013-10-14"], 0, NEWER, "2013-10-14") is None


def test_timeline_steps_one_date_and_stop_at_the_other():
    from mapflow_next.core.timeline import NEWER, OLDER, neighbour
    assert neighbour(TIMELINE_DAYS, "2013-10-14", 1, OLDER, "2025-03-20") == "2019-06-30"
    assert neighbour(TIMELINE_DAYS, "2013-10-14", -1, OLDER, "2025-03-20") is None
    assert neighbour(TIMELINE_DAYS, "2019-07-04", 1, OLDER, "2025-03-20") is None
    assert neighbour(TIMELINE_DAYS, "2025-03-20", -1, NEWER, "2019-06-30") == "2019-07-04"
    assert neighbour(TIMELINE_DAYS, "2019-07-04", -1, NEWER, "2019-06-30") is None


def test_timeline_fills_the_other_date_with_the_default_but_never_the_same():
    from mapflow_next.core.timeline import NEWER, OLDER, partner
    from mapflow_next.core.wayback import WaybackImage
    images = [WaybackImage(i, day, 0.3, "Maxar", 17, day < "2014") for i, day in enumerate(TIMELINE_DAYS)]
    assert partner(images, "2013-10-14", NEWER).captured == "2025-03-20"
    assert partner(images, "2025-03-20", NEWER).captured == "2019-06-30"        # the oldest in full detail
    assert partner(images, "2019-06-30", OLDER).captured == "2025-03-20"
    assert partner(images[:1], "2025-03-20", OLDER) is None
