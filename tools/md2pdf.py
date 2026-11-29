"""Render a Markdown file to a phone-friendly A4 PDF with headless Edge (tables and diagrams survive WhatsApp).

Usage: py md2pdf.py <in.md> <out.pdf>
"""
import html
import pathlib
import subprocess
import sys
import tempfile

from markdown_it import MarkdownIt

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
CSS = """
@page { size: A4; margin: 14mm 13mm; }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 10.5pt; line-height: 1.45; color: #1a1a1a; }
h1 { font-size: 19pt; margin: 0 0 4pt; }
h2 { font-size: 13.5pt; margin: 18pt 0 6pt; padding-top: 6pt; border-top: 1px solid #ddd; }
h3 { font-size: 11.5pt; margin: 12pt 0 4pt; }
h2, h3 { break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 10pt; font-size: 9.5pt; break-inside: avoid; }
th, td { border: 1px solid #c8c8c8; padding: 3pt 6pt; vertical-align: top; text-align: left; }
th { background: #f0f0f0; }
pre { font-family: Consolas, monospace; font-size: 7.8pt; background: #f6f6f6; padding: 8pt; border-radius: 4pt; white-space: pre; break-inside: avoid; }
code { font-family: Consolas, monospace; }
blockquote { margin: 8pt 0; padding: 6pt 10pt; border-left: 3pt solid #999; background: #fafafa; }
ul, ol { padding-left: 18pt; }
li { margin: 2pt 0; }
hr { border: 0; border-top: 1px solid #ddd; margin: 16pt 0 8pt; }
"""


def main():
    src, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]).resolve()
    body = MarkdownIt("commonmark").enable("table").render(src.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        page = pathlib.Path(tmp, "page.html")
        page.write_text(f'<!doctype html><meta charset="utf-8"><title>{html.escape(src.stem)}</title>'
                        f"<style>{CSS}</style>{body}", encoding="utf-8")
        subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        f"--user-data-dir={tmp}\\profile", f"--print-to-pdf={out}", page.as_uri()],
                       check=True, timeout=120, capture_output=True)
    assert out.exists() and out.stat().st_size > 10_000, "PDF missing or empty"
    print(out, out.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
