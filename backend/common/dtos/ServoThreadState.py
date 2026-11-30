from pydantic import BaseModel, Field
from typing import List

from dtos.LinuxCNCError import LinuxCNCError


class ServoThreadStateDTO(BaseModel):

    task_state: int = Field(default=0, description="1 = ESTOP, 2 = ESTOP_RESET, 3 = OFF, 4 = ON")
    estop: int = Field(default=1, description="1 = Active, 0 = Clear")
    task_mode: int = Field(default=0, description="1 = Manual, 2 = Auto, 3 = MDI")

    position: tuple[float, ...] = Field(default=(0.0,) * 9)
    actual_position: tuple[float, ...] = Field(default=(0.0,) * 9)
    relative_position: tuple[float, ...] = Field(default=(0.0,) * 9)

    state: int = Field(default=0)
    file: str = Field(default="")
    homed: tuple[int, ...] = Field(default=(0, 0, 0))

    interp_state: int = Field(default=1, description="1=IDLE, 2=RUNNING, 3=PAUSED, 4=WAITING")
    g5x_index: int = Field(default=1)

    g5x_offset: tuple[float, ...] = Field(default=(0.0,) * 9)
    g92_offset: tuple[float, ...] = Field(default=(0.0,) * 9)
    current_line: int = Field(default=0)
    total_lines: int = Field(default=0)
    #: A print job runs: from Start (its homing / levelling included) until
    #: the program has ended (JobTracker). file is the job's file then.
    job_active: bool = Field(default=False)

    errors: List[LinuxCNCError] = Field(
        default_factory=list,
        description=(
            "Bounded recent LinuxCNC error-channel history. Each entry "
            "carries the raw NML ``kind`` (integer) so power-users can "
            "research the exact code; the frontend ships a translation "
            "table for the operator-facing message."
        ),
    )

