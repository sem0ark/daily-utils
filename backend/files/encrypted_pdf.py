import secrets
from io import BytesIO
from pathlib import Path

import pymupdf


def encrypt_pdf(pdf: bytes, password: str) -> bytes:
    """Return a standard AES-256 encrypted PDF readable by PDF.js and PyMuPDF."""
    if not password:
        raise ValueError("An encryption password is required")
    source = pymupdf.open(stream=pdf, filetype="pdf")
    encrypted = BytesIO()
    try:
        source.save(
            encrypted,
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw=password,
            owner_pw=secrets.token_urlsafe(24)[:40],
        )
        return encrypted.getvalue()
    finally:
        source.close()


def decrypt_pdf(encrypted: bytes, password: str) -> bytes:
    """Decrypt a standard PDF into runtime bytes for processing or PDF.js."""
    if not password:
        raise ValueError("A password is required for encrypted PDFs")
    document = pymupdf.open(stream=encrypted, filetype="pdf")
    try:
        if document.is_encrypted and not document.authenticate(password):
            raise ValueError("Invalid encrypted PDF password or data")
        output = BytesIO()
        document.save(output)
        return output.getvalue()
    finally:
        document.close()


def decrypt_pdf_file(file_path: Path, password: str) -> bytes:
    return decrypt_pdf(file_path.read_bytes(), password)
