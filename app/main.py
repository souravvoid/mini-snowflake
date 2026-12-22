from fastapi import FastAPI

app = FastAPI(title="Mini-Snowflake")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
