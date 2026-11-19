import hashlib
import io
import json
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from backend.config import ROOT

LIMIT = 28_000_000


def products():
    return json.loads((ROOT / 'knowledge' / 'products.json').read_text(encoding='utf-8'))


def validate_office(data, main):
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            files = archive.infolist()
            names = set(archive.namelist())
            if (main not in names or '[Content_Types].xml' not in names or len(files) > 2000
                    or len(names) != len(files) or sum(item.file_size for item in files) > 140_000_000):
                raise ValueError
            for item in files:
                name = item.filename
                if (PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts or '\\' in name or ':' in name
                        or 'vbaproject' in name.lower() or '/embeddings/' in name.lower() or item.flag_bits & 1
                        or (item.file_size > 1_000_000 and item.file_size > 300 * max(item.compress_size, 1))):
                    raise ValueError
            if archive.testzip() is not None:
                raise ValueError
    except (BadZipFile, ValueError, RuntimeError) as exc:
        raise ValueError('Документ Office имеет неподдерживаемую или небезопасную структуру.') from exc


def extract(data, kind):
    if not data or len(data) > LIMIT:
        raise ValueError('Размер документа превышает допустимый предел.')
    try:
        if kind == 'txt':
            text = data.decode('utf-8-sig')
            if '\0' in text:
                raise ValueError
            pages = [text]
        elif kind == 'pdf' and data.startswith(b'%PDF-'):
            from pypdf import PdfReader
            document = PdfReader(io.BytesIO(data), strict=True)
            if document.is_encrypted or len(document.pages) > 150:
                raise ValueError
            pages = [page.extract_text() or '' for page in document.pages]
        elif kind == 'docx':
            from docx import Document
            validate_office(data, 'word/document.xml')
            document = Document(io.BytesIO(data))
            cells = [' | '.join(cell.text for cell in row.cells) for table in document.tables for row in table.rows]
            pages = ['\n'.join([paragraph.text for paragraph in document.paragraphs] + cells)]
        else:
            raise ValueError
    except Exception as exc:
        raise ValueError('Формат не поддерживается, документ поврежден или защищен.') from exc
    chunks = [{'page': index, 'text': text[offset:offset + 1400]} for index, text in enumerate(pages, 1)
              for offset in range(0, min(len(text), 100_000), 1400) if text[offset:offset + 1400].strip()]
    if len(chunks) > 2000:
        raise ValueError('Документ содержит слишком много текста.')
    return hashlib.sha256(data).hexdigest(), chunks
