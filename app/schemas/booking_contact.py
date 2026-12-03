from pydantic import BaseModel


class BookingContact(BaseModel):
    real_name: str
    phone_number: str
    email: str
