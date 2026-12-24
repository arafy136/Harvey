"""Decision makers API: find who to write to at a lead's company, and save the chosen person into the lead."""

from fastapi import APIRouter
from pydantic import Field

from app.api.followups import OUTREACH, WORK, Strict, _fail, _who
from app.services import decision_maker_service as makers
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/decision-makers", tags=["decision-makers"])


class KeyIn(Strict):
    key: str = Field(max_length=600)


class KeysIn(Strict):
    keys: list[str] = Field(min_length=1, max_length=200)


class PersonIn(KeyIn):
    name: str = Field(max_length=80)
    title: str = Field(default="", max_length=120)
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=40)
    link: str = Field(default="", max_length=500)


class UseIn(KeyIn):
    index: int = Field(ge=0, le=50)
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=40)


class AskIn(KeyIn):
    index: int = Field(ge=0, le=50)
    what: str = Field(pattern="^(email|phone)$")


class SecretIn(Strict):
    api_key: str = Field(min_length=8, max_length=300)


def _try(work):
    try:
        return work()
    except ValueError as error:
        _fail(error)


@router.get("")
def overview(principal: SessionPrincipal = WORK):
    return _try(lambda: makers.overview(_who(principal)))


@router.post("/open")
def open_lead(payload: KeyIn, principal: SessionPrincipal = WORK):
    return _try(lambda: makers.details(_who(principal), payload.key))


@router.post("/find")
def find(payload: KeysIn, principal: SessionPrincipal = WORK):
    return _try(lambda: makers.start(_who(principal), payload.keys))


@router.post("/stop")
def stop(principal: SessionPrincipal = WORK):
    makers.stop(_who(principal))
    return {"ok": True}


@router.post("/person")
def add_person(payload: PersonIn, principal: SessionPrincipal = WORK):
    return _try(lambda: makers.add_person(_who(principal), **payload.model_dump()) or {"ok": True})


@router.post("/use")
def use_person(payload: UseIn, principal: SessionPrincipal = WORK):
    return _try(lambda: makers.use_person(_who(principal), **payload.model_dump()))


@router.post("/ask")                                        # spends the owner's GetProspect credits: the owner's click only
def ask(payload: AskIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: makers.ask_getprospect(_who(principal), payload.key, payload.index, payload.what))


@router.get("/getprospect")
def key_status(principal: SessionPrincipal = OUTREACH):
    return _try(makers.key_status)


@router.post("/getprospect")
def save_key(payload: SecretIn, principal: SessionPrincipal = OUTREACH):
    return _try(lambda: makers.save_key(payload.api_key))
