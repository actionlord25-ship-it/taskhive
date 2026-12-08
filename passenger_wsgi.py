"""Entry point for Hostinger / cPanel-style Passenger hosting."""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from app import app as application  # noqa: E402
