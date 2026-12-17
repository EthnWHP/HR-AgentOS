"""工作台和 CSV 共用同一份统计结果。None 表示无基数或数据源不可用。"""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel


class Metric(BaseModel):
    label: str
    definition: str
    current: int
    previous: int
    total: int
    change_pct: float | None


class Day(BaseModel):
    date: date
    jobs: int | None
    resumes: int | None
    interviews: int | None
    conversations: int | None


class Band(BaseModel):
    key: Literal["high", "middle", "low"]
    label: str
    count: int
    percent: float | None


class Distribution(BaseModel):
    total: int
    bands: list[Band]


class Ratio(BaseModel):
    key: str
    label: str
    definition: str
    numerator: int | None
    denominator: int | None
    percent: float | None


class Dashboard(BaseModel):
    scope: Literal["personal"]
    days: int
    start_date: date
    end_date: date
    previous_start: date
    previous_end: date
    as_of: datetime
    metrics: dict[str, Metric | None]
    trend: list[Day]
    distribution: Distribution | None
    funnel: list[Ratio] | None
    ratios: list[Ratio]
    unavailable: list[str]
