from typing import Any
from pydantic import BaseModel, Field


class PurchaseRequest(BaseModel):
    store_id: str = Field(..., min_length=1)
    product_id: str = Field(..., min_length=1)
    quantity: int = Field(..., ge=1, le=10000)


class ManualSaleRequest(BaseModel):
    store_id: str = Field(..., min_length=1)
    product_id: str = Field(..., min_length=1)
    quantity: int = Field(..., ge=1, le=10000)


class WithdrawRequest(BaseModel):
    amount: float = Field(..., gt=0)
    note: str | None = Field(default=None, max_length=240)


class UpgradeStageRequest(BaseModel):
    target_stage: str = Field(..., pattern="^(shop|chain)$")


class SimulateDaysRequest(BaseModel):
    days: int = Field(default=5, ge=1, le=30)
    seed: int | None = Field(default=None)


class CreateRuleRequest(BaseModel):
    store_id: str = Field(..., min_length=1)
    product_id: str = Field(..., min_length=1)
    min_stock_threshold: int = Field(..., ge=0, le=5000)
    order_quantity: int = Field(..., ge=1, le=5000)
    enabled: bool = Field(default=True)


class UpdateRuleRequest(BaseModel):
    min_stock_threshold: int | None = Field(default=None, ge=0, le=5000)
    order_quantity: int | None = Field(default=None, ge=1, le=5000)
    enabled: bool | None = Field(default=None)


class ApiResponse(BaseModel):
    ok: bool = True
    data: dict[str, Any]