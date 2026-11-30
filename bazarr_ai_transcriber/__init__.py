"""Local AI transcription & translation backend for Bazarr.

Serves two APIs Bazarr already speaks, so Bazarr stays the only subtitle manager:
  * whisper-asr-webservice API  (Bazarr "Whisper" provider)   -> POST /asr, /detect-language
  * Lingarr content API          (Bazarr translator "Lingarr") -> POST /api/translate/content
"""
__version__ = "0.1.0"
