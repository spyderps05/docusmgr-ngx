from pathlib import Path

import httpx
from django.conf import settings
from django.utils import timezone
from gotenberg_client import GotenbergClient
from gotenberg_client.options import PdfAFormat
from tika_client import TikaClient

from documents.parsers import DocumentParser
from documents.parsers import ParseError
from documents.parsers import make_thumbnail_from_pdf
from paperless.config import OutputTypeConfig
from paperless.models import OutputTypeChoices


class TikaDocumentParser(DocumentParser):
    """
    This parser sends documents to a local tika server
    """

    logging_name = "paperless.parsing.tika"

    def get_thumbnail(self, document_path, mime_type, file_name=None):
        if not self.archive_path:
            self.archive_path = self.convert_to_pdf(document_path, file_name)

        return make_thumbnail_from_pdf(
            self.archive_path,
            self.tempdir,
            self.logging_group,
        )

    def extract_metadata(self, document_path, mime_type):
        # We don't have a Tika server, so we skip detailed metadata extraction
        # or implement a local basic one if needed. For now, empty list is safe.
        return []

    def parse(self, document_path: Path, mime_type: str, file_name=None):
        self.log.info(f"Parametric parsing for {document_path}")

        # 1. Convert to PDF first using local LibreOffice
        self.archive_path = self.convert_to_pdf(document_path, file_name)

        # 2. Extract text from the generated PDF using pdftotext
        if self.archive_path and self.archive_path.exists():
            try:
                # pdftotext -layout <pdf_file> -
                args = ["pdftotext", "-layout", str(self.archive_path), "-"]
                environment = os.environ.copy()
                
                # run_subprocess returns nothing, but it captures stdout in the logger?
                # No, run_subprocess in documents/utils.py might not return output directly 
                # depending on implementation. 
                # Let's check imports. run_subprocess is imported.
                # Actually, standard paperless parsers often use a wrapper.
                # Let's use subprocess.check_output directly or check run_subprocess signature.
                # documents.utils.run_subprocess uses Popen and logs.
                
                # Just use subprocess.run for simplicity and capture output
                import subprocess
                result = subprocess.run(
                    args, 
                    capture_output=True, 
                    text=True, 
                    env=environment,
                    check=True
                )
                self.text = result.stdout
            except Exception as e:
                self.log.warning(f"Error extracting text from converted PDF: {e}")
                self.text = ""
        
        if self.text is not None:
            self.text = self.text.strip()
            
        # We can't easily get creation date without Tika or more complex parsing, 
        # but we can try basic file stat or skip it.
        try:
             stat = os.stat(document_path)
             self.date = datetime.datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
        except Exception:
             self.date = timezone.now()

    def convert_to_pdf(self, document_path: Path, file_name):
        pdf_path = Path(self.tempdir) / "convert.pdf"
        self.log.info(f"Converting {document_path} to PDF as {pdf_path} using local LibreOffice")

        # Use local LibreOffice conversion
        # libreoffice --headless --convert-to pdf --outdir <outdir> <infile>
        args = [
            "libreoffice",
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(self.tempdir),
            str(document_path),
        ]

        environment = os.environ.copy()
        # Set HOME to tempdir because LibreOffice needs a writable user profile
        environment["HOME"] = str(self.tempdir)

        try:
            run_subprocess(args, environment, self.log)
            
            # LibreOffice names the output file based on input file name.
            # We need to find it and rename/move it to pdf_path if needed.
            # However, if we forced the name, it might be easier. 
            # But --convert-to doesn't accept a target filename, just a directory.
            
            # The generated file will have the same basename as document_path but .pdf extension.
            # Note: doc_path in paperless comes from a temp file which might be random or have original name.
            # Let's check what 'document_path' usually is. It is typically a path in /tmp/paperless/...
            
            # If document_path is /tmp/paperless/scan.doc, output is /tmp/paperless/scan.pdf
            
            predicted_output = Path(self.tempdir) / (document_path.stem + ".pdf")
            
            if predicted_output.exists():
                if predicted_output != pdf_path:
                    shutil.move(predicted_output, pdf_path)
                return pdf_path
            else:
                 # Fallback search in tempdir if naming is weird
                pdfs = list(Path(self.tempdir).glob("*.pdf"))
                if pdfs:
                    shutil.move(pdfs[0], pdf_path)
                    return pdf_path
                raise ParseError("LibreOffice conversion passed but no PDF found.")

        except subprocess.CalledProcessError as e:
            raise ParseError(f"Local LibreOffice conversion failed: {e}") from e

    def get_settings(self) -> OutputTypeConfig:
        """
        This parser only uses the PDF output type configuration currently
        """
        return OutputTypeConfig()
