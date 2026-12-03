from enum import Enum


class BaseEnum(str, Enum):
    def __str__(self):
        return self.value

    def __repr__(self):
        return self.value


class IntentType(BaseEnum):
    SEARCH_SPACE = "SEARCH_SPACE"
    ADD_RULES = "ADD_RULES"
    ADD_SPACE = "ADD_SPACE"
    APPLY_PEER_GROUP = "APPLY_PEER_GROUP"
    MAKE_RESERVATION = "MAKE_RESERVATION"
    PROPOSE_AGREEMENT = "PROPOSE_AGREEMENT"
    APPROVE_AGREEMENT = "APPROVE_AGREEMENT"
    SIGNUP_USER = "SIGNUP_USER"
    CREATE_USER_PROFILE = "CREATE_USER_PROFILE"
