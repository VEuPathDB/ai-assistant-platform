from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, ConfigDict, Field, field_validator

from assistant_core.platform.telemetry import TurnTelemetry


class MessageUsage(TurnTelemetry):
    model_config = ConfigDict(extra="ignore")

    total_tokens: int = 0
    cost_usd: str = "0"

    @field_validator("cost_usd", mode="before")
    @classmethod
    def _coerce_cost(cls, value: object) -> str:
        if value is None:
            return "0"
        return str(value)

    def cost_decimal(self) -> Decimal:
        try:
            return Decimal(self.cost_usd)
        except InvalidOperation:
            return Decimal(0)


class MessageMetadata(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    trace_id: str | None = Field(None, alias="traceId")
    created_at: str | None = Field(None, alias="createdAt")
    site_id: str | None = Field(None, alias="siteId")
    mode: str | None = None
    usage: MessageUsage | None = None
