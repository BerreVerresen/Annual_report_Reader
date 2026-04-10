from __future__ import annotations

import os
from typing import Any


def get_secret(key: str, default: Any = None) -> Any:
    try:
        import streamlit as st

        if key in st.secrets:
            return st.secrets[key]
    except Exception:
        pass
    return os.getenv(key, default)
