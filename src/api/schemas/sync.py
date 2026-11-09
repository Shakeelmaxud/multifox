from typing import Any

from pydantic import BaseModel, Field


class SyncStartRequest(BaseModel):
    source: str = Field(description="Name of the source profile (must be running)")
    targets: list[str] = Field(
        min_length=1,
        description="Names of the target profiles (must be running, not the source)",
    )


class SyncEventRequest(BaseModel):
    type: str = Field(
        description=(
            "Event type: mouse_move, click_at, type, key, mouse_down, mouse_up, "
            "mouse_wheel, key_down, key_up"
        )
    )
    params: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Event params: mouse_move/click_at {x, y}; type {text, selector?}; "
            "key/key_down/key_up {key}; mouse_wheel {delta_x?, delta_y?}"
        ),
    )
