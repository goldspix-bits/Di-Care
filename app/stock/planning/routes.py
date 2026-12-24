"""HTTP routes for the stock that a day needs and for what is set aside."""

from datetime import date

from fastapi import APIRouter, Request

from app.identity.access import Access
from app.sessions.routes import ERRORS, Caller
from app.stock.planning import service
from app.stock.planning.contracts import DayPlan, SetAside


def planning_router(access: Access, reader: Caller) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["planning"], responses=ERRORS)

    @router.get("/stock-plan", operation_id="readDayPlan", response_model=DayPlan)
    def plan(request: Request, day: date) -> DayPlan:
        subject, binding = reader(request)
        found = service.read_plan(access, subject, binding, day)
        reader(request)
        return found

    @router.get("/stock-aside", operation_id="readSetAside", response_model=SetAside)
    def aside(request: Request) -> SetAside:
        subject, binding = reader(request)
        found = service.read_set_aside(access, subject, binding)
        reader(request)
        return found

    return router
