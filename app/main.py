"""Точка входа FastAPI."""
from fastapi import FastAPI
from app.api.routers import router

app = FastAPI(title="Document Recognition Service")
app.include_router(router)
