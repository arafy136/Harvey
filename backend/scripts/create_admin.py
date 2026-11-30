"""Create Harvey's initial local administrator without putting a password in history."""

from getpass import getpass
from pathlib import Path
import sys


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.db.schema import initialize_database
from app.services.auth_service import create_initial_admin


def main() -> None:
    """Interactively create the only initial administrator account."""

    print("Harvey initial administrator setup")
    email = input("Administrator email: ")
    password = getpass("Password (minimum 12 characters): ")
    confirmation = getpass("Confirm password: ")

    if password != confirmation:
        raise SystemExit("Passwords do not match; no account was created.")

    initialize_database()
    try:
        user = create_initial_admin(email, password)
    except ValueError as error:
        raise SystemExit(f"Administrator was not created: {error}") from None

    print(f"Administrator account created for {user.email}.")


if __name__ == "__main__":
    main()
