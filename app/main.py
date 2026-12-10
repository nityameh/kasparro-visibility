"""Application entrypoint. Routes will be added in later phases under app/api/."""
from fastapi import FastAPI

app = FastAPI(
    title="Kasparro AI Visibility Analysis",
    version="0.1.0",
    description="Analyses saved AI answers for brand visibility, with a human review gate on export.",
)


@app.get("/health", tags=["meta"])
def health() -> dict:
    return {"status": "ok", "service": "kasparro-visibility", "version": app.version}
