"""The run form as data: model → area → imagery → processing request. Pure Python.

The UI edits a `RunDraft`; the draft says what is missing (`issues`), what it will cost
(`estimate`) and what to send (`payload`). Keeping this out of the widgets is what makes the
main scenario testable without QGIS.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple, Union

from .models import BillingType, DataProvider, Model, Project, UserStatus
from .tile_layers import TileOffer, TileParams, nearest_zoom, user_defined
from .wayback import WaybackImage, day_text, same_zoom
from .wayback import source_params as wayback_source_params

MIN_BILLED_AREA_KM2 = 1.0
# The imagery kinds a processing with several sources takes (the server refuses the others)
MULTI_SOURCE_KINDS = frozenset({"provider", "tile", "wayback"})
MIN_ORDER = "min_order"     # Issue.code: the area is smaller than the imagery's provider sells
# Issue.code: Run waits for the capture date of a chosen Esri Wayback image over the area. It holds the run, not the
# cost: the date changes nothing the cost depends on
WAITING = "waiting"


@dataclass
class AreaOfInterest:
    name: str
    geometry: dict                  # GeoJSON geometry in WGS84
    area_km2: float                 # union of the parts, ellipsoidal
    max_bbox_km2: float = 0.0       # largest lat-lon bounding box of one polygon
    polygons: int = 1
    layer_id: Optional[str] = None
    layer_features: int = 0         # polygons (features) in the layer
    selected: int = 0               # of those, selected and used as the area (0: the whole layer)


@dataclass
class ImageryChoice:
    """Where the pixels come from. Exactly one of the five kinds."""
    kind: str                                   # provider | my_imagery | catalog | tile | wayback
    label: str
    provider: Optional[DataProvider] = None     # kind == provider
    zoom: Optional[int] = None
    mosaic_id: Optional[str] = None             # kind == my_imagery
    image_ids: List[str] = field(default_factory=list)   # my_imagery (optional) or catalog
    catalog_provider: Optional[str] = None      # kind == catalog: the provider the image is ordered from
    min_area_km2: float = 0.0                   # kind == catalog: the smallest order the image's provider sells
    tile_layer_id: Optional[str] = None         # kind == tile: the QGIS layer…
    tile_name: str = ""                         # …its name
    tile_params: Optional[TileParams] = field(default=None, repr=False)     # …and what is sent for it
    wayback: Optional[WaybackImage] = None      # kind == wayback: the image; None while no date is chosen
    acquisition_date: Optional[str] = None      # kind == wayback: the date sent with the run, YYYY-MM-DD

    @classmethod
    def from_wayback(cls, image: Optional[WaybackImage], acquisition_date: Optional[str] = None) -> "ImageryChoice":
        """An Esri Wayback image (spec/002_G). None: Esri Wayback is chosen, a date not yet."""
        if image is None:
            return cls("wayback", "Esri Wayback")
        return cls("wayback", f"Esri Wayback · {day_text(image.captured) or 'no date'} · zoom {image.zoom}",
                   zoom=image.zoom, wayback=image, acquisition_date=acquisition_date)

    @classmethod
    def from_provider(cls, provider: DataProvider, zoom: Optional[int] = None) -> "ImageryChoice":
        zoom = provider.nearest_zoom(zoom)
        return cls("provider", f"{provider.display_name} · zoom {zoom}", provider=provider, zoom=zoom)

    @classmethod
    def from_mosaic(cls, mosaic_id: str, name: str, image_id: Optional[str] = None,
                    image_name: str = "") -> "ImageryChoice":
        """A whole collection, or one image of it."""
        label = f"{name} · {image_name}" if image_id and image_name else name
        return cls("my_imagery", label, mosaic_id=mosaic_id, image_ids=[image_id] if image_id else [])

    def with_collection_name(self, old: str, new: str) -> None:
        """A chosen collection (or one of its images) was renamed: the label starts with the collection's name."""
        if self.kind == "my_imagery" and self.label.startswith(old):
            self.label = new + self.label[len(old):]

    @classmethod
    def from_catalog(cls, image_id: str, provider_name: str, zoom: Optional[int], label: str,
                     min_area_km2: float = 0.0, status: Optional[UserStatus] = None) -> "ImageryChoice":
        """`provider_name` is the search result's; the user's `status` may order the image from another one."""
        if status is not None:
            provider_name = status.processing_provider(provider_name)
        return cls("catalog", label, image_ids=[image_id], catalog_provider=provider_name, zoom=zoom,
                   min_area_km2=min_area_km2 or 0.0)

    @classmethod
    def from_tile(cls, offer: TileOffer, zoom: Optional[int] = None) -> "ImageryChoice":
        """A usable QGIS tile layer, at the offered zoom nearest to `zoom` (18 when it is None)."""
        zoom = nearest_zoom(offer.params.zooms, zoom)
        return cls("tile", f"{offer.name} · zoom {zoom}", zoom=zoom, tile_layer_id=offer.layer_id,
                   tile_name=offer.name, tile_params=offer.params)

    @property
    def identity(self) -> tuple:
        """What tells one imagery choice from another (the key of the cost answer)."""
        if self.provider:
            source = self.provider.name
        elif self.kind == "tile":
            source = self.tile_layer_id
        elif self.kind == "wayback":
            source = self.wayback.release if self.wayback else None     # the date sent changes no price
        else:
            source = self.mosaic_id
        kind = self.tile_params.source_type if self.tile_params else ""
        address = self.tile_params.url if self.tile_params else ""
        return self.kind, source, kind, address, self.zoom, tuple(self.image_ids)

    @property
    def source_name(self) -> str:
        """The imagery's provider as a person reads it."""
        if self.kind == "tile":
            return "QGIS tile layer"
        if self.kind == "wayback":
            return "Esri Wayback"
        if self.kind == "provider" and self.provider:
            return self.provider.display_name
        if self.kind == "catalog":
            return (self.catalog_provider or "Catalog").replace("_", " ").title()
        return "My imagery"

    @property
    def allowed_with_several_sources(self) -> bool:
        return self.kind in MULTI_SOURCE_KINDS

    def same_source(self, other: "ImageryChoice") -> bool:
        """The server's SOURCES_IDENTICAL rule: the same provider at the same zoom, or the same tile address."""
        if self.kind != other.kind:
            return False
        if self.kind == "provider":
            return self.provider.name == other.provider.name and self.zoom == other.zoom
        if self.kind == "tile":
            return self.tile_params.url == other.tile_params.url
        if self.kind == "wayback":
            return bool(self.wayback and other.wayback and self.wayback.captured == other.wayback.captured)
        return False

    @property
    def price_per_km2(self) -> Optional[float]:
        """Known locally for basemaps; your own imagery and Esri Wayback are free; catalog prices come from /cost."""
        if self.kind == "provider" and self.provider:
            return self.provider.price_at(self.zoom)
        if self.kind in ("my_imagery", "wayback"):
            return 0.0
        return None

    def source_params(self, credentials: Optional[Tuple[str, str]] = None) -> dict:
        """The `sourceParams` of the request. `credentials` (login, password) go into a tile layer's
        `userDefined` and nowhere else."""
        if self.kind == "tile":
            return {"userDefined": user_defined(self.tile_params, self.zoom, credentials)}
        if self.kind == "provider":
            return {"dataProvider": {"providerName": self.provider.name, "zoom": str(self.zoom)}}
        if self.kind == "my_imagery":
            # One or the other, never both (the API rejects the pair as an invalid body):
            # the chosen images, or the whole collection
            if self.image_ids:
                return {"myImagery": {"imageIds": list(self.image_ids)}}
            return {"myImagery": {"mosaicId": self.mosaic_id}}
        if self.kind == "catalog":
            params = {"dataProvider": (self.catalog_provider or "").lower(), "imageIds": list(self.image_ids)}
            if self.zoom is not None:
                params["zoom"] = int(self.zoom)
            return {"imagerySearch": params}
        if self.kind == "wayback":
            if self.wayback is None:
                raise ValueError("No Esri Wayback date is chosen")
            return wayback_source_params(self.wayback, self.acquisition_date)
        raise ValueError(f"Unknown imagery kind {self.kind}")


def ordered_pair(first: ImageryChoice, second: ImageryChoice) -> Tuple[ImageryChoice, ImageryChoice]:
    """Change detection on Esri Wayback (spec/002_G § Change detection): the older image first, both on the lower
    of their zooms. At different zooms, a difference in detail would come out as changes."""
    pair = sorted((first, second), key=lambda choice: choice.wayback.captured)
    images = same_zoom([choice.wayback for choice in pair])
    return tuple(ImageryChoice.from_wayback(image, choice.acquisition_date)
                 for image, choice in zip(images, pair))


def processing_meta(imagery: "ImageryChoice", version: str = "") -> Dict[str, str]:
    """Where the processing came from, as the current plugin reports it (values are strings)."""
    if imagery.kind == "provider":
        source = imagery.provider.name.lower()
    elif imagery.kind == "my_imagery":
        source = "my imagery"
    elif imagery.kind == "tile":
        source = imagery.tile_params.meta_source
    elif imagery.kind == "wayback":
        source = "esri wayback"
    else:
        source = "imagery search"
    meta = {"source-app": "qgis", "source": source}
    if version:
        meta["version"] = version
    return meta


@dataclass
class Estimate:
    billed_km2: float
    model_price: float
    options_price: float
    imagery_price: Optional[float]

    @property
    def per_km2(self) -> Optional[float]:
        if self.imagery_price is None:
            return None
        return self.model_price + self.options_price + self.imagery_price

    @property
    def credits(self) -> Optional[int]:
        """Mapflow rounds the total up to whole credits."""
        if self.per_km2 is None:
            return None
        return int(math.ceil(round(self.billed_km2 * self.per_km2, 6)))


@dataclass
class Issue:
    """Something that stops the run. `field` tells the form which step to point at."""
    field: str      # model | area | imagery | account
    text: str
    # Ways out, shown as links next to the text: (label, where) with where one of "top_up",
    # "pricing" or "support". The form knows the addresses.
    links: Tuple[Tuple[str, str], ...] = ()
    code: str = ""  # what kind of issue, where the form offers a fix of its own: MIN_ORDER
    sources: Tuple[int, ...] = ()   # the sources (indexes) an imagery issue is about, for the group of each


@dataclass
class Coverage:
    """How the area meets the chosen imagery that has a footprint (My imagery, or one catalog image). Worked
    out on the map side (it takes geometry)."""
    name: str                                       # the collection or the image
    overlaps: bool
    clipped: Optional[AreaOfInterest] = None        # the part of the area inside the imagery


@dataclass
class RunDraft:
    model: Optional[Model] = None
    options: Set[str] = field(default_factory=set)
    aoi: Optional[AreaOfInterest] = None
    imagery: Optional[ImageryChoice] = None         # source 0
    extra_imagery: List[Optional[ImageryChoice]] = field(default_factory=list)     # sources 1..N-1
    name: str = ""
    name_edited: bool = False
    scenario_id: Optional[str] = None
    coverage: Optional[Coverage] = None             # set for imagery with a footprint; None for basemaps
    description: str = ""

    # ---- derived ----

    @property
    def processed_area(self) -> Optional[AreaOfInterest]:
        """What gets processed and billed: for imagery with a footprint (My imagery, or one catalog image),
        the part of the area inside the imagery; otherwise the area itself."""
        if self.aoi and self.coverage and self.coverage.overlaps and self.coverage.clipped:
            return self.coverage.clipped
        return self.aoi

    @property
    def source_count(self) -> int:
        return self.model.source_count if self.model else 1

    @property
    def change_detection(self) -> bool:
        """Two images of one place: any model with exactly two sources, whatever their labels. It runs on two dates
        of Esri Wayback (spec/002_G § Change detection)."""
        return self.source_count == 2

    def titled(self, index: int, text: str) -> str:
        """`text` about the source at `index`: with several sources it starts with the source's title."""
        return f"{self.model.source_title(index)}: {text}" if self.source_count > 1 else text

    def source_choices(self) -> List[Optional[ImageryChoice]]:
        """The imagery of every source in index order, `None` for one not chosen yet."""
        choices = [self.imagery] + list(self.extra_imagery)
        return (choices + [None] * self.source_count)[:max(self.source_count, 1)]

    def source(self, index: int) -> Optional[ImageryChoice]:
        """The choice of source `index`; `None` when not chosen or outside the model."""
        if index < 0 or index >= self.source_count:
            return None
        return self.source_choices()[index]

    def set_source(self, index: int, choice: Optional[ImageryChoice]) -> None:
        """Source 0 is `imagery`, the others `extra_imagery`. An index outside the model changes nothing."""
        if index < 0 or index >= self.source_count:
            return
        if index == 0:
            self.imagery = choice
            return
        while len(self.extra_imagery) < index:
            self.extra_imagery.append(None)
        self.extra_imagery[index - 1] = choice

    def fit_sources(self) -> None:
        """Make the choices fit the model. One source: no extra sources. Several: as many extra sources as the
        model has, and a kind the server refuses (My imagery, catalog) becomes "not chosen"; change detection takes
        only Esri Wayback. Idempotent."""
        if self.source_count == 1:
            self.extra_imagery = []
            return
        self.extra_imagery = list(self.extra_imagery)[:self.source_count - 1]

        def fits(choice: Optional[ImageryChoice]) -> bool:
            if choice is None:
                return False
            return choice.kind == "wayback" if self.change_detection else choice.allowed_with_several_sources

        if self.imagery is not None and not fits(self.imagery):
            self.imagery = None
        self.extra_imagery = [c if fits(c) else None for c in self.extra_imagery]

    def duplicate_sources(self) -> List[Tuple[int, int]]:
        """Pairs (i, j), i < j, of sources that are the same imagery."""
        choices = self.source_choices()
        return [(i, j) for i in range(len(choices)) for j in range(i + 1, len(choices))
                if choices[i] is not None and choices[j] is not None and choices[i].same_source(choices[j])]

    def default_name(self) -> str:
        parts = [self.model.short_name if self.model else "Processing"]
        if self.aoi:
            parts.append(self.aoi.name)
        return " · ".join(parts)

    def effective_name(self) -> str:
        return (self.name.strip() if self.name_edited and self.name.strip() else self.default_name())[:255]

    def estimate(self) -> Optional[Estimate]:
        if not self.model or not self.aoi:
            return None
        if self.source_count > 1:
            prices = [c.price_per_km2 if c else None for c in self.source_choices()]
            imagery_price = None if any(p is None for p in prices) else sum(prices)
        else:
            imagery_price = self.imagery.price_per_km2 if self.imagery else None
        return Estimate(billed_km2=max(self.processed_area.area_km2, MIN_BILLED_AREA_KM2),
                        model_price=self.model.base_price,
                        options_price=self.model.price(self.options) - self.model.base_price,
                        imagery_price=imagery_price)

    def issues(self, project: Optional[Project], status: Optional[UserStatus],
               server_cost: Optional[int] = None) -> List[Issue]:
        found: List[Issue] = []
        if project is not None and not project.role.can_run:
            found.append(Issue("account", "You can view this shared project but not start processings in it."))
        if not self.model:
            found.append(Issue("model", "Choose what to map."))
        if not self.aoi:
            found.append(Issue("area", "Choose an area on the map."))
        elif self.coverage and not self.coverage.overlaps:
            found.append(Issue("area", f"The area doesn't overlap “{self.coverage.name}”. Choose an area inside "
                                       "the imagery, or use its extent."))
        else:
            area = self.processed_area
            if area.area_km2 <= 0:
                found.append(Issue("area", "The area layer has no polygons."))
            limit = project.aoi_area_limit_km2 if project else 0
            if limit and area.area_km2 > limit:
                found.append(Issue("area", f"The area is {area.area_km2:,.2f} km², your plan allows "
                                           f"{limit:,.2f} km² per processing."))
            elif limit and area.max_bbox_km2 > limit:
                found.append(Issue("area", f"One polygon's bounding box is {area.max_bbox_km2:,.2f} km², "
                                           f"over the {limit:,.2f} km² limit. Split it into smaller polygons."))
            if status and status.max_aois and area.polygons > status.max_aois:
                found.append(Issue("area", f"Use up to {status.max_aois} polygons in one processing "
                                           f"(this layer has {area.polygons})."))
        if self.change_detection:
            found.extend(self._pair_issues())
        elif self.source_count > 1:
            for i, choice in enumerate(self.source_choices()):
                title = self.model.source_title(i)
                if choice is None:
                    found.append(Issue("imagery", f"Choose imagery for {title}.", sources=(i,)))
                elif not choice.allowed_with_several_sources:
                    found.append(Issue("imagery", self.titled(i, "Choose a data provider or a QGIS tile layer."),
                                       sources=(i,)))
            for i, j in self.duplicate_sources():
                found.append(Issue("imagery", f"{self.model.source_title(i)} and {self.model.source_title(j)} are "
                                              "the same imagery. Choose a different one for each image.",
                                   sources=(i, j)))
        if not self.imagery:
            if self.source_count == 1:
                found.append(Issue("imagery", "Choose imagery."))
        elif self.imagery.kind == "wayback" and self.imagery.wayback is None:
            if self.source_count == 1:
                found.append(Issue("imagery", "Choose a date of Esri Wayback."))
        else:
            # The plan access and the minimum order are checked for source 0 only: catalog and My imagery are
            # not offered for a processing with several sources (the server refuses them).
            if self.imagery.kind == "catalog" and status is not None \
                    and not status.can_search(self.imagery.catalog_provider):
                found.append(Issue("account", f"{self.imagery.source_name} imagery isn't included in your plan. "
                                              "Switch to a Premium plan, or ask support to enable it.",
                                   (("See plans", "pricing"), ("Contact support", "support"))))
            minimum, source = self.min_order(status)
            if self.aoi and minimum and self.processed_area.area_km2 < minimum:
                found.append(Issue("area", f"{source} sells at least {minimum:,.2f} km² per order; the area is "
                                           f"{self.processed_area.area_km2:,.2f} km². Choose a larger area or "
                                           "confirm to enlarge it automatically.", code=MIN_ORDER))
        if status and not found:
            if status.billing is BillingType.credits:
                estimate = self.estimate()
                cost = server_cost if server_cost is not None else (estimate.credits if estimate else None)
                if cost is not None and cost > status.remaining_credits:
                    found.append(Issue("account", f"This run needs {cost:,} credits; you have "
                                                  f"{status.remaining_credits:,}.", (("Top up", "top_up"),)))
            elif status.billing is BillingType.area and self.aoi:
                if self.processed_area.area_km2 > status.remaining_area_km2:
                    found.append(Issue("account", f"This run needs {self.processed_area.area_km2:,.2f} km²; you have "
                                                  f"{status.remaining_area_km2:,.2f} km² left."))
        return found

    def _pair_issues(self) -> List[Issue]:
        """Change detection: two images of Esri Wayback, of two dates."""
        first, second = self.source_choices()
        if any(c is None or c.kind != "wayback" or c.wayback is None for c in (first, second)):
            return [Issue("imagery", "Choose two dates of Esri Wayback.", sources=(0, 1))]
        if first.same_source(second):
            return [Issue("imagery", "Both images are of one date. Choose two different dates.", sources=(0, 1))]
        return []

    def min_order(self, status=None) -> Tuple[float, str]:
        """(km², source name): the smallest order the chosen imagery's provider sells; 0 when it has no minimum."""
        if self.source_count > 1:
            found = [(c.provider.min_area_km2, c.source_name) for c in self.source_choices()
                     if c is not None and c.kind == "provider" and c.provider]
            return max(found, key=lambda pair: pair[0], default=(0.0, ""))
        if not self.imagery:
            return 0.0, ""
        minimum = self.imagery.min_area_km2
        if self.imagery.kind == "provider" and self.imagery.provider:
            minimum = max(minimum, self.imagery.provider.min_area_km2)
        elif self.imagery.kind == "catalog" and status is not None:
            minimum = max(minimum, status.min_area_for(self.imagery.catalog_provider))
        return minimum, self.imagery.source_name

    def payload(self, project_id: str, version: str = "",
                credentials: Union[None, Tuple[str, str], Dict[int, Tuple[str, str]]] = None) -> dict:
        """The `POST /processings/v2` body (also accepted by `/processing/cost/v2` and `/cost/details/v2`).
        A model with one source gets `params.sourceParams`; a model with several gets `params.sources`, one
        item per source in index order. Never both.

        `credentials`: the login and password of a tile layer, for the start only; the cost request has none.
        One source: a (login, password) tuple. Several sources: a dict {index: (login, password)}."""
        if not (self.model and self.aoi and self.imagery):
            raise ValueError("The draft is incomplete")
        if self.source_count > 1:
            choices = self.source_choices()
            if any(choice is None for choice in choices):
                raise ValueError("The draft is incomplete")
            if credentials is not None and not isinstance(credentials, dict):
                raise ValueError("A processing with several sources takes credentials by source index")
            by_index = credentials or {}
            params = {"sources": [choice.source_params(by_index.get(i)) for i, choice in enumerate(choices)]}
        else:
            if isinstance(credentials, dict):
                raise ValueError("A processing with one source takes a (login, password) tuple")
            params = {"sourceParams": self.imagery.source_params(credentials)}
        body = {
            "name": self.effective_name(),
            "projectId": project_id,
            "wdId": self.model.id,
            "geometry": self.processed_area.geometry,
            "params": params,
            "blocks": self.model.blocks_payload(self.options),
            "meta": processing_meta(self.imagery, version),
        }
        if self.description.strip():
            body["description"] = self.description.strip()
        return body
