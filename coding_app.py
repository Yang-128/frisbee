"""Isolated local Frisbee Developer Coding Mode service.

No consumer chat, general model picker, or extension assessment routes are mounted.
This is the only FastAPI surface allowed to expose Hydrogen Free Tier selection.
"""
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from coding_routes import router as coding_router
from runtime import RESOURCE_DIR

app = FastAPI(title="Frisbee Developer Coding Mode",
              docs_url=None, redoc_url=None, openapi_url=None)
app.state.hydrogen_free_surface = True
app.mount("/static", StaticFiles(directory=RESOURCE_DIR / "static"), name="static")
app.include_router(coding_router)
