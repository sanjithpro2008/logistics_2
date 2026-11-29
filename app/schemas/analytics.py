from __future__ import annotations

from pydantic import Field

from app.schemas.common import LooseModel


class AnalyticsOut(LooseModel):
    """Superset of the frontend Analytics type. Every value is computed from stored data."""

    totalShipments: int
    consolidatedTrips: int
    capacityUtilizationPct: float
    emptyReturnDistanceKm: float
    returnLoadsMatched: int
    estimatedSavings: float
    averageSavingsPerBusiness: float
    safetyHolds: int
    truckMatchingSuccessRatePct: float
    monthlyTrend: list[dict] = Field(default_factory=list)
    utilizationByTruck: list[dict] = Field(default_factory=list)
    savingsByCategory: list[dict] = Field(default_factory=list)


class DashboardOut(LooseModel):
    metrics: dict
    recentShipments: list[dict] = Field(default_factory=list)
    recommendedCombinations: list[dict] = Field(default_factory=list)
    recentMatches: list[dict] = Field(default_factory=list)
    safetyAlerts: list[dict] = Field(default_factory=list)
    costComparison: list[dict] = Field(default_factory=list)
    capacityUtilization: list[dict] = Field(default_factory=list)
