"""Legge scansioni, tabelle e PowerPoint con Docling (github.com/docling-project/docling, licenza MIT).

Lo lancia tutor/lettore.py come programma a parte, con il Python del componente facoltativo: qui non si importa niente del tutor.
  lettura_docling.py --prepara MODELLI
  lettura_docling.py --controlla MODELLI
  lettura_docling.py MODELLI FILE USCITA.json [PAGINE_SCANSIONATE]     (pagine da 1, separate da virgole)
Sullo stdout: «PAGINE fatte totale». In USCITA: {"pagine": [{"testo", "tabelle"}, …]}, una voce per pagina o diapositiva.
"""
import json
import os
import re
import shutil
import sys
from pathlib import Path

# Solo pesi .safetensors, che non contengono codice, fermi alle versioni provate.
MODELS = {"docling-project/docling-layout-heron": ("8f39ad3c0b4c58e9c2d2c84a38465abf757272d8", ["*.json", "*.safetensors"]),
          "docling-project/docling-models": ("2199320848bb9a8a519d22e4b528185a4f9a6f64", ["model_artifacts/tableformer/accurate/*"])}
BATCH = 8


def prepare(folder: Path):
    os.environ["HF_HUB_DISABLE_XET"] = "1"      # download normale: passa anche dalle reti che bloccano quello veloce
    from huggingface_hub import snapshot_download
    for repo, (revision, patterns) in MODELS.items():
        snapshot_download(repo, revision=revision, allow_patterns=patterns, local_dir=folder / repo.replace("/", "--"))
    if sys.platform != "darwin":                # sul Mac le scansioni le legge macOS; altrove RapidOCR, che ha i modelli con sé
        import rapidocr
        shutil.copytree(Path(rapidocr.__file__).parent / "models", folder / "RapidOcr", dirs_exist_ok=True)


def page_text(doc, page: int) -> dict:
    from docling_core.types.doc.document import ContentLayer
    text = doc.export_to_markdown(page_no=page, included_content_layers={ContentLayer.BODY, ContentLayer.NOTES}, compact_tables=True, escape_html=False, escape_underscores=False, image_placeholder="")
    text = re.sub(r"^#{1,6} +", "", text, flags=re.M)       # i titoli restano righe normali, come nel testo dei PDF
    text = re.sub(r"^\|.*\|$", lambda m: re.sub(r" *\| *", "|", m[0]), text, flags=re.M)    # «|» isolate conterebbero come parole
    return {"testo": re.sub(r"\n{3,}", "\n\n", text).strip(), "tabelle": sum(1 for t in doc.tables if any(p.page_no == page for p in t.prov))}


def pdf_converter(models: Path, scanned: bool):
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import OcrMacOptions, OcrMode, PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    opts = PdfPipelineOptions(artifacts_path=models, do_table_structure=True, do_ocr=scanned, enable_remote_services=False,
                              allow_external_plugins=False)
    if scanned:
        if sys.platform == "darwin":
            opts.ocr_options = OcrMacOptions(lang=["iso:it", "iso:en"], mode=OcrMode.FULL_PAGE)
        else:
            opts.ocr_options = RapidOcrOptions(lang=["iso:it"], mode=OcrMode.FULL_PAGE)
        opts.images_scale = 2.0
    return DocumentConverter(allowed_formats=[InputFormat.PDF], format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})


def read_pdf(models: Path, path: Path, scanned: set[int]) -> list[dict]:
    import pypdfium2
    with pypdfium2.PdfDocument(path) as pdf:
        total = len(pdf)
    out, converters, page, errors = [], {}, 1, []
    while page <= total:
        kind, last = page in scanned, page
        while last < total and last - page + 1 < BATCH and (last + 1 in scanned) == kind:
            last += 1
        if kind not in converters:
            converters[kind] = pdf_converter(models, kind)
        try:
            doc = converters[kind].convert(path, page_range=(page, last)).document
            out += [page_text(doc, p) for p in range(page, last + 1)]
        except Exception as e:                  # una pagina rovinata non ferma le altre: per queste resta il testo del PDF
            print(f"pagine {page}-{last}: {e!r}", file=sys.stderr)
            errors += range(page, last + 1)
            out += [{"testo": "", "tabelle": 0} for _ in range(page, last + 1)]
        print("PAGINE", last, total, flush=True)
        page = last + 1
    if total and len(errors) == total:
        raise SystemExit("Nessuna pagina letta")
    return out


def read_pptx(path: Path) -> list[dict]:
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import DocumentConverter
    doc = DocumentConverter(allowed_formats=[InputFormat.PPTX]).convert(path).document
    return [page_text(doc, p) for p in sorted(doc.pages)]


def check(models: Path):
    """Legge davvero una pagina con una tabella, come scansione e come PDF normale: se manca qualcosa il componente non va attivato."""
    from tempfile import TemporaryDirectory
    from PIL import Image, ImageDraw, ImageFont
    page = Image.new("RGB", (1240, 1754), "white")
    draw, font = ImageDraw.Draw(page), ImageFont.load_default(28)
    for r in range(4):
        for c in range(3):
            draw.rectangle((120 + 340 * c, 300 + 70 * r, 460 + 340 * c, 370 + 70 * r), outline="black", width=2)
            draw.text((140 + 340 * c, 316 + 70 * r), ("Sede", "Deficit", "Segni")[c] if r == 0 else "Emiparesi", "black", font)
    with TemporaryDirectory() as t:
        path = Path(t) / "prova.pdf"
        page.save(path, resolution=150)
        read_pdf(models, path, set())           # si ferma con un errore se non riesce
        if "Emiparesi" not in read_pdf(models, path, {1})[0]["testo"]:
            raise SystemExit("La prova di lettura non ha riconosciuto il testo")


def main(args: list[str]):
    if args[0] == "--prepara":
        return prepare(Path(args[1]))
    os.environ["HF_HUB_OFFLINE"] = "1"          # da qui in poi non si collega a niente: le sbobine restano sul computer
    if args[0] == "--controlla":
        return check(Path(args[1]))
    models, path, dest = (Path(a) for a in args[:3])
    pages = read_pptx(path) if path.suffix.lower() == ".pptx" else read_pdf(models, path, {int(p) for p in args[3].split(",") if p})
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps({"pagine": pages}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(dest)


if __name__ == "__main__":
    main(sys.argv[1:])
