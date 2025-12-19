# server/protocol.py

# -------- ACTIONS --------
REGISTER = "REGISTER"
LOGIN = "LOGIN"
LIST_USERS = "LIST_USERS"
SEND_MESSAGE = "SEND_MESSAGE"
FETCH_MESSAGES = "FETCH_MESSAGES"
LOGOUT = "LOGOUT"
CLEAR_CHAT = "CLEAR_CHAT"
# -------- COMMON FIELDS --------
FIELD_ACTION = "action"
FIELD_USERNAME = "username"
FIELD_IMAGE_B64 = "image_b64"

FIELD_FROM = "from"
FIELD_TO = "to"
FIELD_PAYLOAD_B64 = "payload_b64"
FIELD_REQ_ID = "req_id"
FIELD_TYPE = "type"          # opsiyonel (push mesajlar için)
TYPE_PUSH_MESSAGE = "PUSH_MESSAGE"
