
from fastapi import FastAPI
from datetime import datetime, timezone

app = FastAPI(
    title="Harvey",
    description="The Nova Tek's AI Business Operating System",
    version="0.1.0"
)


@app.get("/")
async def home():
    return {
        "agent": "Harvey",
        "company": "The Nova Tek",
        "status": "online",
        "message": "Harvey is ready to operate.",
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "agent": "Harvey",
        "backend": "operational"
    }
