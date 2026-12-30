"""Validované nastavení, identita sond a datové typy měření."""

from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, field_validator, model_validator

Role = Literal["chamber", "ambient"]
ROLES: tuple[Role, ...] = ("chamber", "ambient")
TimeQuality = Literal["trusted", "user_synced", "unverified"]
Profile = Literal["sauna", "smoker"]
PROFILE_NAMES = {"sauna": "Sauna", "smoker": "Udírna"}


class StrictModel(BaseModel):
    """Odmítá neznámá pole a nekonečná čísla."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Probe(StrictModel):
    """Stabilní vazba role na sondu a kalibrační údaje."""

    sensor_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    name: str = Field(min_length=1, max_length=40)
    low_c: FiniteFloat = Field(default=-55, ge=-270)
    high_c: FiniteFloat = Field(default=125, le=1000)
    offset_c: FiniteFloat = Field(default=0, ge=-15, le=15)

    @model_validator(mode="after")
    def validate_range(self):
        """Měřicí rozsah musí mít kladnou šířku."""
        if self.low_c >= self.high_c:
            raise ValueError("Měřicí rozsah sondy musí mít kladnou šířku.")
        return self


class Settings(StrictModel):
    """Jedna verze pracovních mezí a parametrů měření."""

    chamber: Probe = Probe(sensor_id="sim-chamber", name="V udírně")
    ambient: Probe = Probe(sensor_id="sim-ambient", name="Venku")
    minimum_c: FiniteFloat = 65
    target_c: FiniteFloat = 80
    maximum_c: FiniteFloat = 95
    limits_confirmed: bool = False
    interval_s: int = Field(default=5, ge=3, le=15)
    stale_s: int = Field(default=30, ge=10, le=180)
    walk_min: int = Field(default=3, ge=0, le=30)
    horizon_min: FiniteFloat = Field(default=10, ge=1, le=30)
    slope_threshold_c_min: FiniteFloat = Field(default=-0.2, ge=-10, lt=0)
    max_rmse_c: FiniteFloat = Field(default=1.5, gt=0, le=10)
    refuel_delay_s: int = Field(default=60, ge=5, le=600)
    warmup_s: int = Field(default=120, ge=5, le=900)
    intervention_s: int = Field(default=300, ge=0, le=1800)
    repeat_s: int = Field(default=600, ge=600, le=3600)
    lower_hysteresis_c: FiniteFloat = Field(default=2, gt=0, le=10)
    upper_hysteresis_c: FiniteFloat = Field(default=3, gt=0, le=10)

    @model_validator(mode="after")
    def validate_relationships(self):
        """Kontroluje stabilní mapování, měřicí rozsah a logiku mezí."""
        if self.chamber.sensor_id == self.ambient.sensor_id:
            raise ValueError("Každá role musí mít jiné ID sondy.")
        probe = self.chamber
        if not probe.low_c + probe.offset_c <= self.minimum_c < self.target_c < self.maximum_c <= probe.high_c + probe.offset_c:
            raise ValueError("Meze musí ležet v rozsahu sondy a splňovat minimum < cíl < maximum.")
        if self.maximum_c - self.minimum_c <= max(self.lower_hysteresis_c, self.upper_hysteresis_c):
            raise ValueError("Hystereze musí být menší než šířka pracovního pásma.")
        if self.stale_s < 2 * self.interval_s:
            raise ValueError("Zastarání musí být alespoň dvojnásobek intervalu.")
        return self


@dataclass(frozen=True)
class Reading:
    """Výsledek jediného pokusu o měření před kalibrací."""

    raw_c: float | None
    error: str | None = None


class TemperatureSource(Protocol):
    """Dva nezávislé výsledky čtení v rámci jednoho snímacího cyklu."""

    def read(self, settings: Settings, elapsed_s: float) -> dict[Role, Reading]:
        """Vrací aktuální výsledek podle přiřazených stabilních ID."""
        ...


class BatchDetails(StrictModel):
    """Produkt a obsluha zadané údaje bez sdílení pracovních mezí mezi dávkami."""

    product: str = Field(min_length=1, max_length=80)
    mass_kg: FiniteFloat | None = Field(default=None, gt=0, le=500)
    note: str | None = Field(default=None, max_length=240)
    product_id: str | None = Field(default=None, max_length=40, pattern=r"^[a-z0-9-]+$")
    thickness_mm: FiniteFloat | None = Field(default=None, gt=0, le=1000)
    chamber_volume_l: FiniteFloat | None = Field(default=None, gt=0, le=10000)
    planned_minutes: int | None = Field(default=None, ge=1, le=10080)

    @field_validator("product", "note", mode="before")
    @classmethod
    def clean_text(cls, value):
        if not isinstance(value, str):
            return value
        return value.strip()
