import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth import require_api_key
from app.database.dependencies import get_db
from app.models.agent import Agent
from app.routers import api_keys, runs, traces, users
from app.schemas.agent import AgentCreate, AgentRead
from app.strict_json import StrictJSONRoute
from app.sweeper import inactive_after, run_sweeper, sweeper_enabled


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the sweeper for as long as the API is up."""
    if not sweeper_enabled():
        yield
        return
    sweeper = asyncio.create_task(run_sweeper(inactive_after()))
    yield
    sweeper.cancel()
    with suppress(asyncio.CancelledError):
        await sweeper


app = FastAPI(title="Perturvia API", lifespan=lifespan)
app.router.route_class = StrictJSONRoute
app.include_router(runs.router)
app.include_router(traces.router)
app.include_router(users.router)
app.include_router(api_keys.router)


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/health/db")
def health_check_db(db: Annotated[Session, Depends(get_db)]):
    db.execute(text("SELECT 1")).scalar_one()
    return {"database": "ok"}


@app.post(
    "/agents", response_model=AgentRead, status_code=201, dependencies=[Depends(require_api_key)]
)
def create_agent(agent: AgentCreate, db: Annotated[Session, Depends(get_db)]):
    new_agent = Agent(name=agent.name, description=agent.description)
    db.add(new_agent)
    db.commit()
    db.refresh(new_agent)

    return new_agent


@app.get("/agents", response_model=list[AgentRead])
def read_agents(db: Annotated[Session, Depends(get_db)]):
    query = select(Agent).order_by(Agent.created_at.desc(), Agent.id.desc())
    agents = db.scalars(query).all()
    return agents


@app.get("/agents/{agent_id}", response_model=AgentRead)
def read_agent(agent_id: UUID, db: Annotated[Session, Depends(get_db)]):
    agent = db.get(Agent, agent_id)

    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")

    return agent
