from fastapi import FastAPI, status

from app.core.exceptions import register_exception_handlers

app = FastAPI(title="Roozgar AI")
register_exception_handlers(app)


@app.get("/", status_code=status.HTTP_200_OK)
def health_check():
    return {"message": "Success"}
