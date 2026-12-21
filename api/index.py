import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ff_library import Handler  # noqa: E402


class handler(Handler):
    pass
