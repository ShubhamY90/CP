"""Give a user a role (custom claim). Run from backend/:  python -m scripts.set_role <email> <role>

Roles: farmer, insurer, auditor, admin. The user sees the new role after their token refreshes
(sign out and in again to see it at once).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import firebase_admin
from firebase_admin import auth, credentials, firestore

from app.services.roles import VALID_ROLES, set_role

CREDENTIALS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "firebase-credentials.json")


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in VALID_ROLES:
        print(f"usage: python -m scripts.set_role <email> <{'|'.join(VALID_ROLES)}>")
        return 2
    if not firebase_admin._apps:
        firebase_admin.initialize_app(credentials.Certificate(CREDENTIALS_PATH))
    user = auth.get_user_by_email(argv[0])
    e = set_role(user.uid, argv[1], auth=auth, db=firestore.client())
    print(f"{e['email']}: {e['from']} -> {e['to']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
