# ================== doc_tutor.py (patched for deep-translator) ==================
"""
Document Reader & Chapter Summarizer for AI Smart Tutor
Supports: PDF, DOCX, TXT, EPUB
Generates: notes, summary, glossary, diagram descriptions
Languages: en, sw, lg (uses OpenAI if OPENAI_API_KEY set; otherwise offline extractive summarizer)
Saves processed documents to SQLite for offline reuse and exports to local_bank.json-compatible entries.
"""

import os
import io
import re
import json
import time
import math
import logging
import sqlite3
import tempfile
import datetime
from dataclasses import dataclass, asdict
from typing import List, Tuple, Dict, Optional

import streamlit as st

# Optional NLP / doc libs
try:
    import pdfplumber
except Exception:
    pdfplumber = None
try:
    import docx
except Exception:
    docx = None
try:
    from ebooklib import epub
    from bs4 import BeautifulSoup
except Exception:
    epub = None
    BeautifulSoup = None

# Optional OpenAI
OPENAI_KEY = os.getenv("OPENAI_API_KEY")
if OPENAI_KEY:
    try:
        import openai
        openai.api_key = OPENAI_KEY
    except Exception:
        openai = None
else:
    openai = None

# Translation (deep-translator)
try:
    from deep_translator import GoogleTranslator
except Exception:
    GoogleTranslator = None

# Logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("doc_tutor")

# DB path
DB_PATH = os.path.join(os.path.dirname(__file__), "documents.db")

# ---------- Translation wrapper ----------
def translate_text_offline(text: str, target_lang_code: str) -> str:
    """
    Use deep-translator GoogleTranslator if OpenAI is unavailable.
    Supported codes: 'en', 'sw', 'lg'
    """
    if not text.strip():
        return text
    if GoogleTranslator is None:
        return text + "\n\n(Translation not available — install deep-translator.)"

    lang_map = {"en": "en", "sw": "sw", "lg": "lg"}  # Luganda is supported as 'lg' in Google
    target = lang_map.get(target_lang_code, "en")
    try:
        translated = GoogleTranslator(source="auto", target=target).translate(text)
        return translated
    except Exception as e:
        logger.error(f"Translation failed for lang={target_lang_code}: {e}")
        return text + "\n\n(Translation failed offline.)"

# ---------- OpenAI wrappers (updated translation) ----------
def openai_translate(text: str, target_lang_code: str) -> str:
    """
    Try OpenAI translation first; fallback to deep-translator.
    """
    if not text.strip():
        return text

    if openai is not None:
        lang_name = {"en": "English", "sw": "Swahili", "lg": "Luganda"}.get(target_lang_code, target_lang_code)
        prompt = f"Translate the following text into {lang_name}. Keep phrasing natural and appropriate for school learners.\n\nText:\n{text}"
        try:
            resp = openai.ChatCompletion.create(
                model="gpt-4o-mini" if hasattr(openai, "ChatCompletion") else "gpt-4o",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=800,
                temperature=0.2
            )
            if "choices" in resp and len(resp["choices"]) > 0:
                content = resp["choices"][0].get("message", {}).get("content") or resp["choices"][0].get("text", "")
                return content.strip()
        except Exception as e:
            logger.warning(f"OpenAI translation failed, falling back: {e}")

    # Fallback: deep-translator
    return translate_text_offline(text, target_lang_code)
