"""Domain objects parsed from Mapflow API responses. Pure Python: no Qt, no QGIS.

Every parser tolerates missing and extra keys, so a non-breaking API change never drops data.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .tile_layers import host_of
from .wayback import ESRI_WAYBACK, FALLBACK_ZOOM, model_zoom


def parse_datetime(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _preview_parts(value: Any) -> List[Tuple[str, dict]]:
    """A catalog image's `previews`: [{url, geometry}], each item possibly a JSON string."""
    parts = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, str):
            try:
                item = json.loads(item)
            except ValueError:
                continue
        if isinstance(item, dict) and item.get("url") and isinstance(item.get("geometry"), dict):
            parts.append((str(item["url"]), item["geometry"]))
    return parts


class BillingType(str, Enum):
    credits = "CREDITS"
    area = "AREA"
    none = "NONE"

    @classmethod
    def parse(cls, value: Any) -> "BillingType":
        try:
            return cls(str(value or "AREA").upper())
        except ValueError:
            return cls.area


class Role(str, Enum):
    readonly = "readonly"
    contributor = "contributor"
    maintainer = "maintainer"
    owner = "owner"

    @property
    def can_run(self) -> bool:
        return self is not Role.readonly

    @property
    def can_manage(self) -> bool:
        """Rename and delete processings."""
        return self in (Role.maintainer, Role.owner)


# ---------- models (workflow definitions) ----------

@dataclass
class Block:
    name: str
    display_name: str
    price: float
    optional: bool

    @classmethod
    def from_api(cls, data: dict) -> "Block":
        return cls(name=data.get("name", ""),
                   display_name=data.get("displayName") or data.get("name", ""),
                   price=_num(data.get("price")),
                   optional=bool(data.get("optional")))


# A WD names its sources with keys (letters, digits, `_` and `-`). Change detection's are `before` and `after`.
_SOURCE_WORDS = {"before": "Before", "after": "After"}


def source_word(label: Optional[str], index: int) -> str:
    """What the plugin calls source `index`: "Before" and "After" for change detection, another WD key as words
    ("t_2020" → "T 2020"), and "Image 1", "Image 2", … (1-based) when the WD names none."""
    words = re.sub(r"[_-]+", " ", label or "").strip()
    if not words:
        return f"Image {index + 1}"
    return _SOURCE_WORDS.get(words.lower()) or words[:1].upper() + words[1:]


def compares_before_after(sources: List["WorkflowSource"]) -> bool:
    """A change detection model: an earlier image (`before`) and a later one (`after`)."""
    return [(s.label or "").lower() for s in sources] == ["before", "after"]


# Under the source groups of a change detection model: Before and After are times, not providers. Swapped, the new
# buildings come out as demolished.
BEFORE_AFTER_HINT = ("Before is the earlier image, After is the later one. The model finds what appeared or "
                     "disappeared between them.")


@dataclass
class WorkflowSource:
    """One imagery input of a workflow definition."""
    index: int
    label: Optional[str] = None

    @property
    def title(self) -> str:
        """What the form calls this source (see `source_word`)."""
        return source_word(self.label, self.index)

    @classmethod
    def list_from_api(cls, items: Any) -> List["WorkflowSource"]:
        """`sources: [{index, label}]` in index order. A missing or invalid list (an old server) is one source."""
        found = []
        for position, item in enumerate(items if isinstance(items, list) else []):
            if isinstance(item, dict):
                index = item.get("index")
                found.append(cls(index if isinstance(index, int) else position, item.get("label") or None))
        return sorted(found, key=lambda source: source.index) or [cls(0, None)]


@dataclass
class Model:
    """A workflow definition: one AI model (or pipeline) with optional blocks."""
    id: str
    name: str
    description: str = ""
    base_price: float = 0.0
    blocks: List[Block] = field(default_factory=list)
    # In /user/status: "default" (Mapflow's), "custom" (made for and connected to this account) or "lab". Empty
    # where the answer doesn't say, as in a project's workflowDefs.
    kind: str = ""
    display_name: str = ""
    created: Optional[datetime] = None
    recommended_zoom: Optional[int] = None      # requirements › sources › xyz › recommended, when Mapflow sets it
    sources: List[WorkflowSource] = field(default_factory=list)
    wayback_zoom: int = FALLBACK_ZOOM           # the zoom it gets Esri Wayback images on (spec/002_G § Zoom)

    @property
    def source_count(self) -> int:
        """How many imagery sources a processing of this model needs (1 when the server sends no list)."""
        return max(1, len(self.sources))

    def source_title(self, index: int) -> str:
        """The title of source `index` (see `WorkflowSource.title`); "Image N" for an index outside the list."""
        source = next((s for s in self.sources if s.index == index), None)
        return source.title if source else f"Image {index + 1}"

    def sources_summary(self) -> str:
        """ "2 images: Before, After" for a model with several sources, "" for one: it says before the run form that
        the model needs more than one image."""
        if self.source_count < 2:
            return ""
        return f"{self.source_count} images: " + ", ".join(s.title for s in self.sources)

    @classmethod
    def from_api(cls, data: dict) -> "Model":
        blocks = [Block.from_api(b) for b in data.get("blocks") or []]
        # Mapflow puts the model's own price in pricePerSqKm and lists its required blocks at 0, so
        # their sum is only a fallback for a definition without pricePerSqKm.
        if data.get("pricePerSqKm") is not None:
            base = _num(data.get("pricePerSqKm"), 0.0)
        else:
            base = sum(b.price for b in blocks if not b.optional)
        return cls(id=str(data.get("id", "")), name=data.get("name", ""),
                   description=data.get("description") or "", base_price=base, blocks=blocks,
                   kind=str(data.get("kind") or "").strip().lower(),
                   display_name=str(data.get("displayName") or "").strip(),
                   created=parse_datetime(data.get("created")),
                   recommended_zoom=_recommended_zoom(data.get("requirements")),
                   sources=WorkflowSource.list_from_api(data.get("sources")),
                   wayback_zoom=model_zoom(data.get("requirements")))

    @property
    def is_custom(self) -> bool:
        """Made for this account and connected to it (`kind: custom` in /user/status)."""
        return self.kind == "custom"

    @property
    def is_lab(self) -> bool:
        """A new Mapflow model, still in the lab (`kind: lab`): any user may run it, but Mapflow lists it only where
        it was turned on (white-maps-backend docs/lab-configs.md)."""
        return self.kind == "lab"

    @property
    def own_card(self) -> bool:
        """It has a card of its own in the gallery, and Mapflow's scenarios never take it by keyword."""
        return self.is_custom or self.is_lab

    @property
    def options(self) -> List[Block]:
        return [b for b in self.blocks if b.optional]

    def price(self, enabled: Optional[set] = None) -> float:
        enabled = enabled or set()
        return self.base_price + sum(b.price for b in self.options if b.name in enabled)

    def blocks_payload(self, enabled: Optional[set] = None) -> List[dict]:
        enabled = enabled or set()
        return [{"name": b.name, "enabled": b.name in enabled} for b in self.options]

    @property
    def short_name(self) -> str:
        """The name without the leading emoji the API puts on default models."""
        text = self.name.strip()
        while text and not text[0].isalnum() and text[0] not in "[(":
            text = text[1:].lstrip()
        return text or self.name


def _recommended_zoom(requirements: Any) -> Optional[int]:
    """The zoom Mapflow recommends for tile sources: the lowest of the recommended range of XYZ (TMS and
    quadkey carry the same range)."""
    sources = requirements.get("sources") if isinstance(requirements, dict) else None
    for name in ("xyz", "tms", "quadkey"):
        source = sources.get(name) if isinstance(sources, dict) else None
        recommended = source.get("recommended") if isinstance(source, dict) else None
        zoom = recommended.get("min_zoom", recommended.get("max_zoom")) if isinstance(recommended, dict) else None
        if isinstance(zoom, (int, float)) and not isinstance(zoom, bool):
            return int(zoom)
    return None


# ---------- imagery sources ----------

ZOOM_MIN, ZOOM_MAX = 17, 21
DEFAULT_ZOOM = 18


@dataclass
class DataProvider:
    """A basemap provider served by Mapflow (Mapbox, ArcGIS World Imagery, …): price depends on zoom."""
    id: str
    name: str            # API name, sent in the processing request
    display_name: str
    prices: Dict[int, float] = field(default_factory=dict)   # zoom -> credits per km²
    preview_url: Optional[str] = None
    preview_max_zoom: Optional[int] = None
    min_area_km2: float = 0.0

    @classmethod
    def from_api(cls, data: dict) -> "DataProvider":
        prices = {}
        for entry in data.get("price") or []:
            try:
                prices[int(entry.get("zoom"))] = _num(entry.get("priceSqKm"))
            except (TypeError, ValueError):
                continue
        return cls(id=str(data.get("id", "")), name=data.get("name", ""),
                   display_name=data.get("displayName") or data.get("name", ""),
                   prices=prices, preview_url=data.get("previewUrl"),
                   preview_max_zoom=data.get("previewUrlMaxZoom"),
                   min_area_km2=_num(data.get("minAreaSqKm", data.get("minAreaSqkm")), 0.0))

    @property
    def zooms(self) -> List[int]:
        """Zoom levels offered for processing: z17–z21 where the provider has them (Mapflow models
        need building-level detail; coarser zooms only lose quality)."""
        offered = [z for z in sorted(self.prices) if ZOOM_MIN <= z <= ZOOM_MAX]
        if offered:
            return offered
        if self.prices:
            return [max(self.prices)]                 # a provider that stops below z17: its sharpest zoom
        return list(range(ZOOM_MIN, ZOOM_MAX + 1))    # no zoom-specific prices: the whole range

    def nearest_zoom(self, wanted: Optional[int]) -> int:
        if wanted is None:
            return max(self.zooms)
        return min(self.zooms, key=lambda z: (abs(z - wanted), -z))

    def price_at(self, zoom: Optional[int]) -> float:
        return self.prices.get(int(zoom), 0.0) if zoom is not None else 0.0


@dataclass
class UserStatus:
    billing: BillingType = BillingType.area
    remaining_credits: int = 0
    remaining_area_km2: float = 0.0
    data_providers: List[DataProvider] = field(default_factory=list)
    search_providers: List[str] = field(default_factory=list)
    review_enabled: bool = False
    max_aois: int = 10
    # Lowercased provider name and display name → the smallest order area it sells (km²)
    min_areas: Dict[str, float] = field(default_factory=dict)
    # Model id and name → its options' descriptions (block name → text), the options' hover texts. From here:
    # the project's models (workflowDefs) come with these descriptions empty
    option_descriptions: Dict[str, Dict[str, str]] = field(default_factory=dict)
    # Every model the account can run, as /user/status lists them (with their `kind`)
    models: List[Model] = field(default_factory=list)

    @classmethod
    def from_api(cls, data: dict) -> "UserStatus":
        providers, seen = [], set()
        for item in data.get("dataProviders") or []:
            provider = DataProvider.from_api(item)
            # Mapflow lists Esri Wayback here but refuses it as a basemap (`dataProvider`): a release goes only as
            # `imagerySearch` (spec/002_G_esri_wayback.md § The provider row)
            if provider.name.lower() == ESRI_WAYBACK:
                continue
            if provider.name and provider.name not in seen:
                seen.add(provider.name)
                providers.append(provider)
        search, min_areas = [], {}
        for item in data.get("searchDataProviders") or []:
            item = item if isinstance(item, dict) else {"name": str(item)}
            search += [str(item[k]) for k in ("name", "displayName") if item.get(k)]
        for item in (data.get("dataProviders") or []) + (data.get("searchDataProviders") or []):
            minimum = _num(item.get("minAreaSqKm", item.get("minAreaSqkm")), 0.0) if isinstance(item, dict) else 0
            for key in (item.get("name"), item.get("displayName")) if minimum else ():
                if key:
                    min_areas[str(key).lower()] = minimum
        descriptions: Dict[str, Dict[str, str]] = {}
        models: List[Model] = []
        for model in data.get("models") or []:
            if not isinstance(model, dict):
                continue
            if model.get("id") and not any(m.id == str(model["id"]) for m in models):
                models.append(Model.from_api(model))
            texts = {str(b["name"]): (b.get("description") or "").strip() for b in model.get("blocks") or []
                     if isinstance(b, dict) and b.get("name")}
            for key in (model.get("id"), model.get("name")):
                if key:
                    descriptions[str(key)] = texts
        return cls(billing=BillingType.parse(data.get("billingType")),
                   remaining_credits=int(_num(data.get("remainingCredits"))),
                   remaining_area_km2=_num(data.get("remainingArea")) / 1e6,
                   data_providers=providers,
                   search_providers=search,
                   review_enabled=bool(data.get("reviewWorkflowEnabled")),
                   max_aois=int(_num(data.get("maxAoisPerProcessing"), 10)) or 10,
                   min_areas=min_areas, option_descriptions=descriptions, models=models)

    @property
    def custom_models(self) -> List["Model"]:
        """The models made for this account (`kind: custom`), newest first."""
        custom = [m for m in self.models if m.is_custom]
        return sorted(custom, key=lambda m: m.created.timestamp() if m.created else 0.0, reverse=True)

    def can_search(self, provider: Optional[str]) -> bool:
        """Whether the plan includes a catalog provider (searchDataProviders, by name or display name).
        An empty list says nothing either way: the server decides."""
        if not self.search_providers or not provider:
            return True
        return provider.lower() in {p.lower() for p in self.search_providers}

    def processing_provider(self, provider: str) -> str:
        """The data provider to order a catalog image from, given its search result's `providerName`. SkyWatch
        names a result by its satellite (skywatch_spot, …), and its generic `skywatch` provider orders any of
        them: it stands in when the plan has it and not the satellite's own."""
        if not self.can_search(provider) and provider.lower().startswith("skywatch_") and self.can_search("skywatch"):
            return "skywatch"
        return provider

    def min_area_for(self, provider: Optional[str]) -> float:
        return self.min_areas.get((provider or "").lower(), 0.0)


def offered_models(project_models: List["Model"], status: Optional["UserStatus"],
                   lab: Sequence["Model"] = ()) -> List["Model"]:
    """The models the run form offers: the project's, then every other model of /user/status (any kind) that the
    project doesn't list, as Mapflow Web does, then the lab models of `GET /models/lab` that neither lists. A custom
    or lab model the project lists too keeps the project's prices and options, and is named and marked as the
    account's."""
    own = {m.id: m for m in (status.custom_models if status else [])}
    for m in lab:
        own.setdefault(m.id, m)
    models = [replace(m, kind=own[m.id].kind, display_name=own[m.id].display_name or m.display_name)
              if m.id in own else m for m in project_models]
    known = {m.id for m in models}
    # The custom ones first (newest first), then the others in the order /user/status lists them, then the lab
    custom = list(status.custom_models if status else [])
    others = [m for m in (status.models if status else []) if not m.is_custom]
    for m in custom + others + list(lab):
        if m.id not in known:
            known.add(m.id)
            models.append(m)
    return models


def lab_models(data: Any) -> List["Model"]:
    """`GET /models/lab`: every active lab model, by display name. Each item holds the model as /user/status does
    (`workflowDef`), and where the caller turned it on, which the plugin doesn't need."""
    found = []
    for item in data if isinstance(data, list) else []:
        model = item.get("workflowDef") if isinstance(item, dict) else None
        if isinstance(model, dict) and model.get("id"):
            found.append(replace(Model.from_api(model), kind="lab"))
    return found


def own_card_models(status: Optional["UserStatus"], lab: Sequence["Model"]) -> List["Model"]:
    """The models with a card of their own in "Custom models": the account's custom ones (newest first), then the
    lab models, those /user/status lists and those of /models/lab, once each."""
    found = list(status.custom_models if status else [])
    known = {m.id for m in found}
    for m in [m for m in (status.models if status else []) if m.is_lab] + list(lab):
        if m.id not in known:
            known.add(m.id)
            found.append(m)
    return found


def is_linked(model: "Model", project_models: List["Model"]) -> bool:
    """Whether the open project lists the model in its workflowDefs."""
    return any(m.id == model.id for m in project_models)


# ---------- projects ----------

# Mapflow makes a default project for every account. Like Mapflow Web, the plugin calls it Home: the place for
# processings that are in no project yet, to be sorted into projects later if the user wants.
HOME = "Home"
HOME_DESCRIPTION = "Processings that are in no project"


@dataclass
class Project:
    id: str
    name: str
    is_default: bool = False
    models: List[Model] = field(default_factory=list)
    owner_email: str = ""
    user_id: Optional[str] = None
    aoi_area_limit_km2: float = 0.0     # 0 = unknown, the backend decides
    role: Role = Role.owner
    description: str = ""
    succeeded: int = 0
    failed: int = 0
    in_progress: int = 0
    total: Optional[int] = None         # processings, when the API reports it
    updated: Optional[datetime] = None
    created: Optional[datetime] = None
    starred: Optional[bool] = None      # pinned, here or in Mapflow Web; None when the answer doesn't say
    _share: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_api(cls, data: dict, current_email: str = "") -> "Project":
        user = data.get("user") or {}
        project = cls(id=str(data.get("id", "")), name=data.get("name", ""),
                      is_default=bool(data.get("isDefault")),
                      models=[Model.from_api(m) for m in data.get("workflowDefs") or []],
                      owner_email=user.get("email") or "", user_id=user.get("id"),
                      aoi_area_limit_km2=_num(user.get("aoiAreaLimit")) / 1e6,
                      description=(data.get("description") or "").strip(),
                      updated=parse_datetime(data.get("updated")), created=parse_datetime(data.get("created")),
                      starred=None if data.get("starred") is None else bool(data.get("starred")),
                      _share=data.get("shareProject") or {})
        counts = data.get("processingCounts") or {}
        project.succeeded = int(_num(counts.get("succeeded")))
        project.failed = int(_num(counts.get("failed")))
        project.in_progress = int(_num(counts.get("inProgress", counts.get("in_progress"))))
        if counts.get("total") is not None:
            project.total = int(_num(counts.get("total")))
        project.role = project.role_of(current_email)
        return project

    def role_of(self, email: str) -> Role:
        """The signed-in user's role. No share section means the user's own project."""
        if not self._share:
            return Role.owner
        email = (email or "").strip().lower()
        if not email:
            return Role.readonly
        for owner in self._share.get("owners") or []:
            if (owner.get("email") or "").strip().lower() == email:
                return Role.owner
        for user in self._share.get("users") or []:
            if (user.get("email") or "").strip().lower() == email:
                try:
                    return Role(user.get("role"))
                except ValueError:
                    return Role.readonly
        return Role.readonly

    def model(self, model_id: str) -> Optional[Model]:
        return next((m for m in self.models if m.id == model_id), None)

    @property
    def members(self) -> int:
        """People who share the project besides its owners."""
        return len(self._share.get("users") or [])

    @property
    def shared(self) -> bool:
        """Shared with other people, or shared with me by someone else."""
        return self.members > 0 or self.role is not Role.owner

    @property
    def title(self) -> str:
        """The name the user sees: Home for the default project, as in Mapflow Web."""
        return HOME if self.is_default else (self.name or "Untitled project")

    @property
    def can_edit(self) -> bool:
        """Rename and delete are offered to the owner, never for the default project (spec/002_A)."""
        return self.role is Role.owner and not self.is_default

    @property
    def processings_count(self) -> int:
        return self.total if self.total is not None else self.succeeded + self.failed + self.in_progress


# ---------- processings ----------

class Status(str, Enum):
    ok = "OK"
    in_progress = "IN_PROGRESS"
    failed = "FAILED"
    refunded = "REFUNDED"
    cancelled = "CANCELLED"
    awaiting = "AWAITING"
    unprocessed = "UNPROCESSED"

    @classmethod
    def parse(cls, value: Any) -> "Status":
        try:
            return cls(str(value).upper())
        except ValueError:
            return cls.unprocessed

    @property
    def is_terminal(self) -> bool:
        return self in (Status.ok, Status.failed, Status.refunded, Status.cancelled)

    @property
    def can_restart(self) -> bool:
        """The statuses the plugin offers Restart for: failed and cancelled, not in progress or awaiting."""
        return self in (Status.failed, Status.cancelled)


@dataclass
class Message:
    code: str
    params: Dict[str, Any] = field(default_factory=dict)
    text: str = ""


def _day(value: Any) -> Optional[date]:
    """A `YYYY-MM-DD` date; None for anything else."""
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


@dataclass
class SourceInfo:
    """What imagery a processing ran on, normalised from the v2 `params.sourceParams` shape."""
    kind: str = "unknown"            # provider | my_imagery | catalog | custom | unknown
    provider: str = ""
    zoom: Optional[int] = None
    mosaic_id: Optional[str] = None
    image_ids: List[str] = field(default_factory=list)
    url: str = field(default="", repr=False)    # custom: the tile address the processing was started with
    source_type: str = ""                       # custom: XYZ | TMS | QUADKEY
    acquired: Optional[date] = None             # catalog: the capture date sent with the run (Esri Wayback)

    @property
    def host(self) -> str:
        """The host of a custom tile address: all that a card shows of it, since an address can carry a key."""
        return host_of(self.url)

    @property
    def is_wayback(self) -> bool:
        """An Esri Wayback image: `image_ids` holds its release."""
        return self.kind == "catalog" and self.provider.lower() == ESRI_WAYBACK

    @classmethod
    def from_params(cls, params: Optional[dict]) -> "SourceInfo":
        source = (params or {}).get("sourceParams")
        if not isinstance(source, dict):
            return cls()

        def zoom(value):
            try:
                return int(value)
            except (TypeError, ValueError):
                return None

        if source.get("dataProvider"):
            p = source["dataProvider"]
            return cls("provider", provider=p.get("providerName") or "", zoom=zoom(p.get("zoom")))
        if source.get("myImagery"):
            p = source["myImagery"]
            return cls("my_imagery", mosaic_id=p.get("mosaicId"), image_ids=list(p.get("imageIds") or []))
        if source.get("imagerySearch"):
            p = source["imagerySearch"]
            return cls("catalog", provider=p.get("dataProvider") or "", zoom=zoom(p.get("zoom")),
                       image_ids=list(p.get("imageIds") or []), acquired=_day(p.get("acquisitionDate")))
        if source.get("userDefined"):
            # The login and password of the layer are never read back
            p = source["userDefined"]
            url, kind = p.get("url"), p.get("sourceType")
            return cls("custom", zoom=zoom(p.get("zoom")), url=url if isinstance(url, str) else "",
                       source_type=kind.upper() if isinstance(kind, str) else "")
        return cls()


@dataclass
class ProcessingSource:
    """One imagery source of a processing, from the output `sources[]`. The login and password of a custom
    layer are never read."""
    index: int = 0
    label: Optional[str] = None
    source_type: str = ""
    data_provider_id: Optional[str] = None
    data_provider_name: Optional[str] = None
    raster_id: str = ""
    raster_tile_url: str = ""
    raster_tilejson_url: str = ""
    info: SourceInfo = field(default_factory=SourceInfo)

    @property
    def title(self) -> str:
        """What the card and the map call this source (see `source_word`)."""
        return source_word(self.label, self.index)

    @property
    def caption(self) -> str:
        """What the split map calls this image: its capture date ("14 Oct 2013"), else its title."""
        day = self.info.acquired
        return f"{day.day} {day:%b %Y}" if day else self.title

    @classmethod
    def from_api(cls, item: dict, position: int = 0) -> "ProcessingSource":
        raster = item.get("rasterLayer") if isinstance(item.get("rasterLayer"), dict) else {}
        index = item.get("index")
        return cls(index=index if isinstance(index, int) else position, label=item.get("label") or None,
                   source_type=item.get("sourceType") or "",
                   data_provider_id=item.get("dataProviderId") or None,
                   data_provider_name=item.get("dataProviderName") or None,
                   raster_id=str(raster.get("id") or ""), raster_tile_url=raster.get("tileUrl") or "",
                   raster_tilejson_url=raster.get("tileJsonUrl") or "",
                   info=SourceInfo.from_params({"sourceParams": item.get("sourceParams")}))


@dataclass
class CostDetails:
    """`POST /processing/cost/details/v2`: the parts of the cost. The answer has no total."""
    data_cost: int = 0
    processing_cost: int = 0
    data_cost_by_source: Dict[int, int] = field(default_factory=dict)

    @classmethod
    def from_api(cls, data: Any) -> "CostDetails":
        data = data if isinstance(data, dict) else {}
        by_source = {}
        for item in data.get("dataCostBySource") or []:
            if isinstance(item, dict) and isinstance(item.get("index"), int):
                by_source[item["index"]] = int(_num(item.get("cost")))
        return cls(data_cost=int(_num(data.get("dataCost"))), processing_cost=int(_num(data.get("processingCost"))),
                   data_cost_by_source=by_source)

    @property
    def total(self) -> int:
        return self.data_cost + self.processing_cost


@dataclass
class Processing:
    id: str
    name: str
    project_id: str = ""
    status: Status = Status.unprocessed
    percent: int = 0
    model_id: str = ""
    model_name: str = ""
    area_km2: float = 0.0
    cost: int = 0
    created: Optional[datetime] = None
    description: str = ""
    raster_tile_url: str = ""
    raster_tilejson_url: str = ""
    vector_tile_url: str = ""
    vector_tilejson_url: str = ""
    messages: List[Message] = field(default_factory=list)
    source: SourceInfo = field(default_factory=SourceInfo)
    enabled_blocks: List[str] = field(default_factory=list)
    review_status: Optional[str] = None
    style_name: Optional[str] = None
    rating: int = 0                     # the user's rating of the results, when Mapflow sends it
    sources: List[ProcessingSource] = field(default_factory=list)   # empty for a response without `sources`

    @classmethod
    def from_api(cls, data: dict) -> "Processing":
        wd = data.get("workflowDef") or {}
        raster = data.get("rasterLayer") or {}
        vector = data.get("vectorLayer") or {}
        review = data.get("reviewStatus") or {}
        messages = []
        for m in data.get("messages") or []:
            if isinstance(m, dict):
                messages.append(Message(code=m.get("code", ""), params=m.get("parameters") or m.get("params") or {},
                                        text=m.get("message") or ""))
        sources = sorted((ProcessingSource.from_api(item, i) for i, item in enumerate(data.get("sources") or [])
                          if isinstance(item, dict)), key=lambda source: source.index) \
            if isinstance(data.get("sources"), list) else []
        return cls(id=str(data.get("id", "")), name=data.get("name") or "",
                   project_id=str(data.get("projectId") or ""),
                   status=Status.parse(data.get("status")),
                   percent=int(_num(data.get("percentCompleted"))),
                   model_id=str(wd.get("id") or ""), model_name=wd.get("name") or "",
                   area_km2=_num(data.get("aoiArea")) / 1e6, cost=int(_num(data.get("cost"))),
                   created=parse_datetime(data.get("created")), description=data.get("description") or "",
                   raster_tile_url=raster.get("tileUrl") or "", raster_tilejson_url=raster.get("tileJsonUrl") or "",
                   vector_tile_url=vector.get("tileUrl") or "", vector_tilejson_url=vector.get("tileJsonUrl") or "",
                   messages=messages, source=SourceInfo.from_params(data.get("params")),
                   enabled_blocks=[b.get("name") for b in data.get("blocks") or []
                                   if isinstance(b, dict) and b.get("enabled")],
                   review_status=review.get("reviewStatus"),
                   style_name=wd.get("styleName") or vector.get("styleName"),
                   rating=_rating(data.get("rating")), sources=sources)

    @property
    def source_list(self) -> List[ProcessingSource]:
        """All sources; a response without `sources` counts as one, from the top-level fields."""
        if self.sources:
            return self.sources
        return [ProcessingSource(index=0, label=None, raster_tile_url=self.raster_tile_url,
                                 raster_tilejson_url=self.raster_tilejson_url, info=self.source)]

    @property
    def is_multi_source(self) -> bool:
        return len(self.sources) > 1

    @property
    def compared(self) -> List[ProcessingSource]:
        """[older, newer] for change detection, which is any processing of exactly two sources, whatever their
        labels (spec/002_G § Change detection); [] for another. The older image is the first one, unless the
        labels say the opposite."""
        if len(self.sources) != 2:
            return []
        labels = [(source.label or "").lower() for source in self.sources]
        return self.sources[::-1] if labels == ["after", "before"] else list(self.sources)

    @property
    def is_done(self) -> bool:
        return self.status is Status.ok

    @property
    def is_running(self) -> bool:
        return not self.status.is_terminal

    @property
    def is_awaiting(self) -> bool:
        """Waiting for its imagery order (a catalog image being bought) to be delivered; nothing runs yet."""
        return self.status is Status.awaiting

    @property
    def needs_review(self) -> bool:
        return self.review_status == "IN_REVIEW"

    @property
    def is_final(self) -> bool:
        """Nothing will change without the user: polling can stop."""
        return self.status.is_terminal and self.review_status != "NOT_ACCEPTED"


def _rating(value: Any) -> int:
    """`rating` as a number or as {"rating": n, "feedback": "…"}; 0 when absent."""
    if isinstance(value, dict):
        value = value.get("rating")
    rating = int(_num(value, 0))
    return rating if 1 <= rating <= 5 else 0


def aois_geojson(data: Any) -> dict:
    """GET /processings/{id}/aois as a FeatureCollection. Mapflow answers with a list of AOIs; an
    {"aois": [...]} object is read too."""
    aois = data.get("aois") if isinstance(data, dict) else data
    features = [{"type": "Feature", "geometry": a["geometry"], "properties": {"id": a.get("id")}}
                for a in aois or [] if isinstance(a, dict) and a.get("geometry")]
    return {"type": "FeatureCollection", "features": features}


@dataclass
class PlannedProcessing:
    """A planned processing (a search template) of the project, as GET /processings/template/project/{id} lists it.
    The plugin only shows it: Mapflow Web manages it."""
    id: str
    name: str
    status: str = ""
    project_id: str = ""

    @classmethod
    def from_api(cls, data: Dict[str, Any]) -> "PlannedProcessing":
        return cls(id=str(data.get("id", "")), name=data.get("name") or "", status=str(data.get("status") or ""),
                   project_id=str(data.get("projectId") or ""))

    @property
    def status_text(self) -> str:
        """The backend's status in sentence case: `SEARCHING` reads `Searching`."""
        return self.status.replace("_", " ").strip().capitalize()

    @property
    def status_tone(self) -> str:
        """The kind of the status pill: one of the plain pill kinds."""
        status = self.status.strip().lower()
        return "err" if status == "failed" else "run" if status == "searching" else "gray"


def planned_processings(data: Any) -> List[PlannedProcessing]:
    """GET /processings/template/project/{id}: a list of templates. Anything else is an empty list, and an item that
    is not an object or has no id is skipped."""
    return [PlannedProcessing.from_api(item) for item in data if isinstance(item, dict) and item.get("id")] \
        if isinstance(data, list) else []


# ---------- imagery catalog and My imagery ----------

@dataclass
class CatalogImage:
    id: str
    provider: str = ""
    product_type: str = ""
    acquired: Optional[datetime] = None
    cloud: Optional[float] = None
    off_nadir: Optional[float] = None
    resolution: Optional[float] = None
    zoom: Optional[int] = None
    preview_type: str = ""
    preview_url: str = ""
    footprint: Optional[dict] = None
    coverage: Optional[float] = None
    min_area_km2: float = 0.0
    # A preview in several pictures, each with its own footprint (Roscosmos): [(url, GeoJSON geometry)]
    parts: List[Tuple[str, dict]] = field(default_factory=list)

    @classmethod
    def from_api(cls, data: dict) -> "CatalogImage":
        def opt(key):
            value = data.get(key)
            return None if value is None else _num(value)

        zoom = data.get("zoom")
        try:
            zoom = int(zoom) if zoom not in (None, "") else None
        except (TypeError, ValueError):
            zoom = None
        return cls(id=str(data.get("id", "")), provider=data.get("providerName") or "",
                   product_type=data.get("productType") or "", acquired=parse_datetime(data.get("acquisitionDate")),
                   cloud=opt("cloudCover"), off_nadir=opt("offNadirAngle"), resolution=opt("pixelResolution"),
                   zoom=zoom, preview_type=(data.get("previewType") or "").lower(),
                   preview_url=data.get("previewUrl") or "", footprint=data.get("footprint"),
                   coverage=opt("aoiIntersectionPercent"), min_area_km2=_num(data.get("minAreaSqkm")),
                   parts=_preview_parts(data.get("previews")))

    @property
    def is_mosaic(self) -> bool:
        return self.product_type.lower() == "mosaic"

    @property
    def key(self) -> str:
        """Tells search results apart. The catalog lists a tiled mosaic (ArcGIS) once per zoom, under the same
        id, so the zoom is part of its key, as in Mapflow Web. Requests still send `id`."""
        return f"{self.id}@z{self.zoom}" if self.preview_type in ("xyz", "tms") and self.zoom is not None \
            else self.id


def _whole(value: Any) -> Optional[int]:
    """A number of the API as a whole number; None for anything else (null, text, a bool)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


@dataclass
class StorageLimits:
    """GET rasters/memory: what an upload may be. None means "no value": the built-in limit applies, or, for
    `free_bytes`, the free space is not known or not limited. Free space can be negative above quota."""
    max_upload_bytes: Optional[int] = None
    max_side_pixels: Optional[int] = None       # maxPixelCount: a limit on a side, as 3.x applied it
    free_bytes: Optional[int] = None
    storage_used_bytes: Optional[int] = None
    storage_limit_bytes: Optional[int] = None

    @classmethod
    def from_api(cls, data: Any) -> "StorageLimits":
        data = data if isinstance(data, dict) else {}
        upload, side = _whole(data.get("maxUploadFileSize")), _whole(data.get("maxPixelCount"))
        limit, free = _whole(data.get("memoryLimit")), _whole(data.get("memoryFree"))
        limit = limit if limit is not None and limit > 0 else None
        free = free if limit is not None else None
        used = max(0, limit - free) if limit is not None and free is not None else _whole(data.get("memoryUsed"))
        return cls(max_upload_bytes=upload if upload and upload > 0 else None,
                   max_side_pixels=side if side and side > 0 else None,
                   # With the storage not limited, Mapflow sends no limit and no free space
                   free_bytes=free, storage_used_bytes=used, storage_limit_bytes=limit)


@dataclass
class Mosaic:
    id: str
    name: str
    created: Optional[datetime] = None
    size_bytes: int = 0
    footprint_wkt: str = ""
    tile_url: str = ""
    tilejson_url: str = ""
    image_count: Optional[int] = None    # None until known
    tags: List[str] = field(default_factory=list)

    @classmethod
    def from_api(cls, data: dict) -> "Mosaic":
        raster = data.get("rasterLayer") or {}
        summary = data.get("status_summary") or data.get("statusSummary") or {}
        count = summary.get("total", data.get("imagesCount", data.get("images_count")))
        tags = data.get("tags")
        return cls(id=str(data.get("id", "")), name=data.get("name") or "",
                   image_count=int(_num(count)) if count is not None else None,
                   created=parse_datetime(data.get("created_at")), size_bytes=int(_num(data.get("sizeInBytes"))),
                   footprint_wkt=data.get("footprint") or "", tile_url=raster.get("tileUrl") or "",
                   tilejson_url=raster.get("tileJsonUrl") or "",
                   tags=[t for t in tags if isinstance(t, str) and t] if isinstance(tags, list) else [])


@dataclass
class MosaicImage:
    """One image in a My imagery collection."""
    id: str
    mosaic_id: str = ""
    filename: str = ""
    preview_s: str = ""
    preview_l: str = ""
    uploaded: Optional[datetime] = None
    size_bytes: int = 0
    pixel_size: Optional[float] = None
    footprint_wkt: str = ""
    available_for_download: bool = True       # absent or null in the API's answer counts as true

    @classmethod
    def from_api(cls, data: dict) -> "MosaicImage":
        meta = data.get("meta_data") or {}
        pixel = meta.get("pixel_size")
        if isinstance(pixel, (list, tuple)) and pixel:
            pixel = pixel[0]
        return cls(id=str(data.get("id", "")), mosaic_id=str(data.get("mosaic_id") or ""),
                   filename=data.get("filename") or "", preview_s=data.get("preview_url_s") or "",
                   preview_l=data.get("preview_url_l") or "", uploaded=parse_datetime(data.get("uploaded_at")),
                   size_bytes=int(_num(data.get("file_size"))),
                   pixel_size=_num(pixel) if pixel is not None else None, footprint_wkt=data.get("footprint") or "",
                   available_for_download=data.get("available_for_download") is None
                   or bool(data.get("available_for_download")))


@dataclass
class ImageDownload:
    """The answer of GET rasters/image/{id}/download: a presigned address of the original file."""
    url: str = ""
    filename: str = ""
    expires_in: int = 0               # seconds

    @classmethod
    def from_api(cls, data: dict) -> "ImageDownload":
        return cls(url=str(data.get("download_url") or ""), filename=str(data.get("filename") or ""),
                   expires_in=int(_num(data.get("expires_in"))))
