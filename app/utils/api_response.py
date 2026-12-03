from fastapi.responses import JSONResponse
from datetime import datetime
from typing import Optional, TypeVar, Generic

T = TypeVar("T")


class APIResponse(JSONResponse, Generic[T]):
    data: Optional[T] = None
    timestamp: str = None

    def __init__(self, data: Optional[T] = None, error: str = None, status_code=200, **kwargs):
        # super().__init__(
        #    data=data, error=error, timestamp=datetime.utcnow().isoformat(), **kwargs
        # )
        super().__init__(
            content={"data": data, "timestamp": datetime.utcnow().isoformat()},
            status_code=status_code,
            **kwargs,
        )
