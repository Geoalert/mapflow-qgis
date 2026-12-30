"""Scenario catalogue: ready-made setups (model + options + zoom) built on Mapflow models. Pure Python.

Model names come from the server per project, so a scenario finds its model by keywords
(`all` must appear, `not` must not). WARNING: a stable scenario → workflow-def id mapping on the
backend would make this exact; keyword matching is the bridge until then.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .models import DEFAULT_ZOOM, ZOOM_MAX, ZOOM_MIN, Model


def normalize(text: str) -> str:
    """Lowercase letters and digits only: '🏠 Buildings' and 'buildings' compare equal."""
    return re.sub(r"[^0-9a-z]+", " ", (text or "").lower()).strip()


@dataclass
class Scenario:
    id: str
    title: str
    categories: List[str]
    model_label: str
    short: str
    long: str = ""
    output: str = ""
    best: str = ""
    uses: List[str] = field(default_factory=list)
    tip: str = ""
    price_short: str = ""
    best_short: str = ""
    cost_main: str = ""
    cost_note: str = ""
    option: str = ""
    image: Optional[str] = None
    icon: Optional[str] = None
    custom: bool = False                # a model Mapflow trains on request: the card asks for access
    apply: Dict = field(default_factory=dict)
    account: bool = False               # a card of one model: the account's custom one, or a lab model
    lab: bool = False                   # …a lab model (GET /models/lab): Mapflow's, new, not made for the account
    images: str = ""                    # "2 images" when the model needs several images (its card's meta line)

    @classmethod
    def from_json(cls, data: dict) -> "Scenario":
        return cls(id=data["id"], title=data["title"], categories=list(data.get("categories") or []),
                   model_label=data.get("modelLabel") or data.get("model") or "", short=data.get("short", ""),
                   long=data.get("long", ""), output=data.get("output", ""), best=data.get("best", ""),
                   uses=list(data.get("uses") or []), tip=data.get("tip", ""),
                   price_short=data.get("priceShort", ""), best_short=data.get("bestShort", ""),
                   cost_main=data.get("costMain", ""), cost_note=data.get("costNote", ""),
                   option=data.get("option", ""), image=data.get("image"), icon=data.get("icon"),
                   custom=bool(data.get("custom")), apply=dict(data.get("apply") or {}))

    @property
    def zoom(self) -> Optional[int]:
        value = self.apply.get("zoom")
        return int(value) if value is not None else None

    @property
    def imagery_hint(self) -> Optional[str]:
        """'my_imagery' or 'search' for scenarios that are about the imagery, not a model preset."""
        return self.apply.get("imagery")

    @property
    def sets_model(self) -> bool:
        """Choosing it sets a model: by keywords (the catalogue's) or by id (an account model's card)."""
        return bool(self.apply.get("model") or self.model_id)

    @property
    def model_id(self) -> Optional[str]:
        """The exact model of an account scenario; the catalogue's scenarios find theirs by keywords."""
        value = self.apply.get("model_id")
        return str(value) if value else None

    def matches(self, query: str) -> bool:
        needle = normalize(query)
        return not needle or needle in normalize(f"{self.title} {self.short} {self.model_label}")


@dataclass
class Resolution:
    """What a scenario means in the current project."""
    model: Optional[Model]
    options: List[str]
    zoom: Optional[int]
    missing_options: List[str]


ACCOUNT_PREFIX = "model:"
CUSTOM_CATEGORY = "custom"
_CUSTOM_MARK = re.compile(r"^\s*\[\s*custom\s*\]\s*", re.IGNORECASE)


def plain(text: str) -> str:
    """A label without the leading emoji the API puts on model names."""
    text = (text or "").strip()
    while text and not text[0].isalnum() and text[0] not in "[(":
        text = text[1:].lstrip()
    return text


def model_title(model: Model) -> str:
    """A model's name for people: its display name (or name) without the leading emoji and the "[custom]" tag
    the API puts there. The section the card is in already says it is custom."""
    return _CUSTOM_MARK.sub("", plain(model.display_name or model.name)).strip() or model.name


def account_scenario(model: Model) -> Scenario:
    """A card for one of the account's custom models, or for a lab model, in the "Custom models" section, as
    Mapflow Web's catalog shows them. Choosing it sets that exact model (by id) and its recommended zoom; the
    options are the model's defaults."""
    title = model_title(model)
    lab = model.is_lab
    zoom = model.recommended_zoom
    price = f"{model.base_price:g} cr/km²" if model.base_price else ""
    best = f"Imagery at zoom {zoom}." if zoom else "The imagery the model was trained on."
    if model.source_count > 1:
        # The card says it before the run form does: the model compares images, one per source
        best = f"{model.sources_summary()}, of the same area. {best}"
    return Scenario(
        id=f"{ACCOUNT_PREFIX}{model.id}", title=title, categories=[CUSTOM_CATEGORY], model_label=title,
        short=model.description or ("A new Mapflow model, still in the lab." if lab else
                                    "A model made for your account."),
        long=model.description or ("A new Mapflow model, still in the lab: any account may run it, and it may still "
                                   "change." if lab else "A model made for your account and connected to it in "
                                   "Mapflow."),
        output="The layers of this model, styled in the Mapflow group.",
        best=best,
        price_short=f"{price} + imagery" if price else "Price in the run form",
        best_short=f"zoom {zoom}" if zoom else "",
        cost_main=f"{model.base_price:g} credits per km² + imagery" if model.base_price else "Shown in the run form",
        cost_note="The run form shows the exact cost of your area before you start.",
        icon="layers", apply={"model_id": model.id, **({"zoom": zoom} if zoom else {})}, account=True, lab=lab,
        # The card's meta line is short: "2 images" there, the labels in the detail ("Works best with")
        images=f"{model.source_count} images" if model.source_count > 1 else "")


class Catalogue:
    def __init__(self, categories: List[dict], scenarios: List[Scenario], image_dir: Path):
        self.categories = categories
        self.scenarios = scenarios
        self.image_dir = image_dir
        self._by_id = {s.id: s for s in scenarios}

    def set_account_models(self, models: List[Model]) -> bool:
        """The account's custom models and the lab models, as cards first in the "Custom models" section, in the
        order given (core.models.own_card_models). The cards of models gone go. True when the cards changed."""
        fresh = [account_scenario(m) for m in models if m.id]
        held = [s for s in self.scenarios if s.account]
        if [(s.id, s.title, s.short, s.price_short, s.best_short, s.images) for s in held] == \
                [(s.id, s.title, s.short, s.price_short, s.best_short, s.images) for s in fresh]:
            return False
        self.scenarios = [s for s in self.scenarios if not s.account] + fresh     # after Mapflow's in "All"
        self._by_id = {s.id: s for s in self.scenarios}
        return True

    @classmethod
    def load(cls, folder: Path) -> "Catalogue":
        data = json.loads((folder / "scenarios.json").read_text(encoding="utf-8"))
        return cls(data["categories"], [Scenario.from_json(s) for s in data["scenarios"]], folder)

    def get(self, scenario_id: Optional[str]) -> Optional[Scenario]:
        return self._by_id.get(scenario_id or "")

    def in_category(self, category: str) -> List[Scenario]:
        if category == "all":
            return list(self.scenarios)
        # The account's own cards lead their section ("Custom models")
        return sorted((s for s in self.scenarios if category in s.categories), key=lambda s: not s.account)

    def search(self, query: str) -> List[Scenario]:
        return [s for s in self.scenarios if s.matches(query)]

    def popular(self, limit: int = 4) -> List[Scenario]:
        return [s for s in self.in_category("popular") if not s.custom][:limit]

    def image_path(self, scenario: Scenario) -> Optional[Path]:
        return self.image_dir / scenario.image if scenario.image else None


def match_model(models: List[Model], rule: Dict) -> Optional[Model]:
    """The model with every `all` keyword and no `not` keyword; the shortest name wins, so
    '🏠 Buildings' beats '🏠 Buildings (Aerial imagery)'."""
    need = [normalize(k) for k in rule.get("all", [])]
    avoid = [normalize(k) for k in rule.get("not", [])]
    fits = [m for m in models
            if all(k in normalize(m.name) for k in need) and not any(k in normalize(m.name) for k in avoid)]
    return min(fits, key=lambda m: len(normalize(m.name))) if fits else None


def resolve(scenario: Scenario, models: List[Model]) -> Resolution:
    rule = scenario.apply.get("model")
    if scenario.model_id:
        model = next((m for m in models if m.id == scenario.model_id), None)
    else:
        # Mapflow's scenarios match Mapflow's models by keyword: an account's custom model named "Forest" must not
        # take the place of "Forest and trees", nor "Buildings change detection" of "Buildings" (a custom or lab
        # model has its own card, matched by id above)
        model = match_model([m for m in models if not m.own_card], rule) if rule else None
    wanted = [normalize(k) for k in scenario.apply.get("options", [])]
    chosen, matched = [], set()
    if model:
        for block in model.options:
            label = normalize(f"{block.display_name} {block.name}")
            hits = [k for k in wanted if k in label]
            if hits:
                chosen.append(block.name)
                matched.update(hits)
    missing = [k for k in scenario.apply.get("options", []) if normalize(k) not in matched]
    return Resolution(model=model, options=chosen, zoom=scenario.zoom, missing_options=missing if model else [])


def scenario_for_model(catalogue: Catalogue, model: Model, options: List[str]) -> Optional[Scenario]:
    """The scenario that best describes a model + options (used when duplicating a processing)."""
    best: Tuple[int, Optional[Scenario]] = (-1, None)
    for scenario in catalogue.scenarios:
        if scenario.model_id:
            if scenario.model_id == model.id:
                return scenario                 # the model's own card
            continue
        rule = scenario.apply.get("model")
        if not rule or model.own_card or match_model([model], rule) is None:
            continue
        res = resolve(scenario, [model])
        score = 10 - abs(len(set(res.options) ^ set(options)))
        if score > best[0]:
            best = (score, scenario)
    return best[1]


def recommended_zoom(scenario: Optional[Scenario]) -> int:
    """The zoom a scenario is tuned for, within the z17–z21 the plugin offers (z18 without a scenario)."""
    zoom = scenario.zoom if scenario else None
    return min(max(zoom or DEFAULT_ZOOM, ZOOM_MIN), ZOOM_MAX)
