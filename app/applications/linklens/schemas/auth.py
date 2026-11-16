from pydantic import BaseModel, ConfigDict


class CurrentUserResponse(BaseModel):
    """返回给前端的当前用户信息。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    employee_no: str
    display_name: str

