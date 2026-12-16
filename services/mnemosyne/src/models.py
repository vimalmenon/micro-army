from pydantic import BaseModel


class TableCounts(BaseModel):
    issues: int = 0
    comments: int = 0
    history: int = 0
    labels: int = 0


class HealthResponse(BaseModel):
    service: str = "mnemosyne"
    status: str = "ok"
    sqlite_path: str
    wal_mode: str
    counts: TableCounts
