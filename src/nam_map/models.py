"""도메인 타입(계획 3.1). 이후 이정표가 필드를 늘린다."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
MaxValue = Annotated[float, Field(gt=0.0, le=1.0)]
# 입력 판정을 통과한 라벨. pedal/studio는 제외되므로 여기 없다.
IncludedLabel = Literal["amp", "amp_cab"]
# 사용자가 labels.json으로 지정할 수 있는 라벨(계획 3.2)
UserLabel = Literal["amp", "amp_cab", "pedal"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AdmissionStatus(StrEnum):
    INCLUDED = "included"
    EXCLUDED = "excluded"
    FAILED = "failed"


class Admission(_Frozen):
    """입력 판정. included는 라벨, excluded/failed는 사유가 반드시 있다."""

    status: AdmissionStatus
    reason: str | None = None
    label: IncludedLabel | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.status is AdmissionStatus.INCLUDED:
            if self.label is None or self.reason is not None:
                raise ValueError("included에는 label이 있고 reason이 없어야 한다")
        elif not self.reason or self.label is not None:
            raise ValueError(f"{self.status}에는 reason이 있고 label이 없어야 한다")
        return self

    @classmethod
    def included(cls, label: IncludedLabel) -> Self:
        return cls(status=AdmissionStatus.INCLUDED, label=label)

    @classmethod
    def excluded(cls, reason: str) -> Self:
        return cls(status=AdmissionStatus.EXCLUDED, reason=reason)

    @classmethod
    def failed(cls, reason: str) -> Self:
        return cls(status=AdmissionStatus.FAILED, reason=reason)


class Gate0Verdict(StrEnum):
    PASS = "pass"
    CAB = "cab"
    NEEDS_REVIEW = "needs_review"


class Gate0Result(_Frozen):
    verdict: Gate0Verdict
    slope_db_per_oct: float
    cep_peak_db: float


class QtechResult(_Frozen):
    max_value: MaxValue
    asr_db: float
    r_ring: float
    d_dyn: float
    q_tech: float = Field(ge=0.0, le=100.0)


class FeatureVector(_Frozen):
    profile_id: Sha256
    max_value: MaxValue
    high_dim: list[float] = Field(min_length=96, max_length=96)
    baseline: list[float] = Field(min_length=72, max_length=72)


class Golden(_Frozen):
    profile_id: Sha256
    max_value: MaxValue
    reference_ir_sha256: Sha256


class Archetype(_Frozen):
    name: str = Field(min_length=1)
    description: str
    goldens: list[Golden] = []


class EqBand(_Frozen):
    """피킹 바이쿼드 1밴드(계획 3.6, U6 게인 한계 ±4.5 dB)."""

    freq_hz: float = Field(ge=100.0, le=10_000.0)
    q: float = Field(ge=0.5, le=4.0)
    gain_db: float = Field(ge=-4.5, le=4.5)


class Recommendation(_Frozen):
    """방식별 상위 5 중 한 후보(계획 3.7)."""

    archetype: str
    method: Literal["baseline", "high_dim"]
    rank: int = Field(ge=1)
    profile_id: Sha256
    distance: float = Field(ge=0.0)
    distance_breakdown: dict[str, float]
    q_tech: float = Field(ge=0.0, le=100.0)
    q_tech_percentile: float = Field(ge=0.0, le=100.0)
    delta_eq: list[EqBand]


class VerificationStatus(StrEnum):
    PASSED = "통과"
    FAILED = "미통과"
    NEEDS_USER = "미검증(사용자 필요)"


class VerificationResult(_Frozen):
    name: str
    status: VerificationStatus
    detail: str


class Approval(_Frozen):
    """다운로드 승인 기록(계획 3.8). 후보 목록 sha256과 승인한 tone ID."""

    candidates_sha256: Sha256
    tone_ids: list[str] = Field(min_length=1)
    approved_at: datetime
