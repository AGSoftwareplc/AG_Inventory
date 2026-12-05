"""Start file for cPanel "Setup Python App" (Passenger / LiteSpeed): Application startup file
passenger_wsgi.py, entry point application. Set AGINV_DATABASE_URL in the app's environment
variables to keep the data in PostgreSQL (see docs/CPANEL.md)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import create_app  # noqa: E402

application = create_app()
