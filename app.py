"""Entry point for Personal Expense Tracker."""

from __future__ import annotations

from config import HOST, PORT
from expense_tracker import create_app


def main() -> None:
    app = create_app()
    app.run(host=HOST, port=PORT, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
