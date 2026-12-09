from pydantic import BaseModel, Field


class HazardZone(BaseModel):
    id: str
    polygon: list[tuple[float, float]]  # (lat, lon)
    type: str  # flood, fire, quake...
    severity: int  # 1-5


class Vehicle(BaseModel):
    id: str
    lat: float
    lon: float
    capacity_kg: float
    load: dict[str, float] = Field(default_factory=dict)
    status: str = "idle"  # idle, en_route, broken


class Warehouse(BaseModel):
    id: str
    lat: float
    lon: float
    stock: dict[str, float]  # {"water": 5000, "food": 2000}


class DemandPoint(BaseModel):
    id: str
    lat: float
    lon: float
    needs: dict[str, float]
    priority: int  # hospital=5, shelter=3, ...
