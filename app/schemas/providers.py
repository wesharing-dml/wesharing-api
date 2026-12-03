from pydantic import BaseModel, Field, field_validator


class BusinessSubmissionRequest(BaseModel):
    registration_number: str = Field(min_length=10, max_length=12)
    company_name: str = Field(min_length=1, max_length=200)
    representative_name: str = Field(min_length=1, max_length=100)
    document_key: str = Field(min_length=1, max_length=1000)
    expected_submission_id: int | None = None
    request_id: str = Field(min_length=36, max_length=36)

    @field_validator("registration_number")
    @classmethod
    def number(cls, v):
        value = v.replace("-", "").replace(" ", "")
        if len(value) != 10 or not value.isascii() or not value.isdigit():
            raise ValueError("사업자등록번호는 10자리 숫자여야 합니다.")
        return value

    @field_validator("company_name", "representative_name")
    @classmethod
    def text(cls, v):
        if not v.strip():
            raise ValueError("필수 정보를 입력해 주세요.")
        return v.strip()


class AccountSubmissionRequest(BaseModel):
    bank_name: str = Field(min_length=1, max_length=100)
    account_number: str = Field(min_length=6, max_length=40)
    account_holder: str = Field(min_length=1, max_length=100)
    document_key: str = Field(min_length=1, max_length=1000)
    expected_submission_id: int | None = None
    request_id: str = Field(min_length=36, max_length=36)

    @field_validator("account_number")
    @classmethod
    def number(cls, v):
        value = v.replace("-", "").replace(" ", "")
        if not 6 <= len(value) <= 30 or not value.isascii() or not value.isdigit():
            raise ValueError("올바른 계좌번호를 입력해 주세요.")
        return value

    @field_validator("bank_name", "account_holder")
    @classmethod
    def text(cls, v):
        if not v.strip():
            raise ValueError("필수 정보를 입력해 주세요.")
        return v.strip()
