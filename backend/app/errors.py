"""Every error has the same shape as the city's: {"error": "CODE", "message": "..."}"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def not_found() -> ApiError:
    """Also for records of another bank, so that nobody can test what exists."""
    return ApiError(404, "NOT_FOUND", "There is nothing here.")


def _answer(status: int, code: str, message: str, **more: str) -> JSONResponse:
    return JSONResponse({"error": code, "message": message, **more}, status)


async def _api_error(_: Request, error: ApiError) -> JSONResponse:
    return _answer(error.status, error.code, error.message)


async def _wrong_input(_: Request, error: RequestValidationError) -> JSONResponse:
    # FastAPI's own answer repeats the input, which may contain a password.
    first = error.errors()[0]
    field = ".".join(str(part) for part in first["loc"][1:])
    return _answer(422, "INVALID", first["msg"], field=field)


async def _http_error(_: Request, error: HTTPException) -> JSONResponse:
    code = {404: "NOT_FOUND", 405: "WRONG_METHOD"}.get(error.status_code, "ERROR")
    return _answer(error.status_code, code, str(error.detail))


async def _unexpected(_: Request, error: Exception) -> JSONResponse:
    return _answer(500, "INTERNAL", "Something went wrong on our side.")


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(RequestValidationError, _wrong_input)
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(Exception, _unexpected)
