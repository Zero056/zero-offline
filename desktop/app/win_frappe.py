"""PDF printing on Windows through Microsoft Edge, which every Windows 10 and 11 PC has."""

import os
import subprocess
import tempfile
from pathlib import Path


def edge():
	for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
		path = Path(os.environ.get(base, "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
		if path.exists():
			return str(path)
	raise RuntimeError("Printing to PDF needs Microsoft Edge")


def apply():
	try:
		# Version 16 drives a Chromium browser itself.
		import frappe.utils.pdf_generator.chrome_pdf_generator as generator
		import frappe.utils.print_utils as utils

		generator.find_or_download_chromium_executable = utils.find_or_download_chromium_executable = edge
	except ImportError:
		pass
	import frappe.utils.pdf as pdf
	import pdfkit

	pdfkit.from_string = from_string
	# These write to /tmp and hand the result to wkhtmltopdf.
	pdf.prepare_header_footer = prepare_header_footer
	pdf.get_cookie_options = lambda: {}


REPEATED = "offline-repeated"


def prepare_header_footer(soup):
	"""Letterhead and footer go into a table around the page: Edge repeats those rows on every page."""
	from frappe.utils.pdf import toggle_visible_pdf

	options, cells = {}, {}
	for name, margin in (("header-html", "margin-top"), ("footer-html", "margin-bottom")):
		found = soup.find_all(id=name)
		for tag in found:
			tag.extract()
		if found:
			toggle_visible_pdf(found[0])
			found[0].attrs.pop("class", None)  # the letterhead itself is marked as hidden in the page body
			cells[name] = found[0]
		else:
			options[margin] = "15mm"
	if not cells:
		return options
	table = soup.new_tag("table", attrs={"class": REPEATED})
	for row, content in (("thead", cells.get("header-html")), ("tfoot", cells.get("footer-html")), ("tbody", list(soup.body.contents))):
		if not content:
			continue
		section, line, cell = soup.new_tag(row), soup.new_tag("tr"), soup.new_tag("td")
		for part in content if isinstance(content, list) else [content]:
			cell.append(part.extract())
		line.append(cell)
		section.append(line)
		table.append(section)
	soup.body.append(table)
	style = soup.new_tag("style")
	own = f"table.{REPEATED}"
	style.string = (
		f"{own} {{ width: 100%; border-collapse: collapse; }} {own} > thead {{ display: table-header-group !important; }} {own} > tfoot {{ display: table-footer-group !important; }} "
		f"{own}, {own} > tbody, {own} > tbody > tr, {own} > tbody > tr > td, {own} div, {own} table {{ page-break-inside: auto !important; break-inside: auto !important; }} "
		f"{own} > * > tr > td {{ padding: 0 !important; border: 0 !important; }}"
	)
	footer = cells.get("footer-html")
	if footer and (number := footer.find(class_="page")):
		# wkhtmltopdf fills these in; Edge counts pages in the margin.
		(number.find_parent("p") or number.parent).extract()
		style.string += " @page { @bottom-center { content: counter(page) ' / ' counter(pages); font: 9pt sans-serif; } }"
	soup.head.append(style)
	return options


def page_rule(options, html):
	"""The paper settings Frappe passes to wkhtmltopdf, as a print style."""
	get = lambda name, default: str(options.get(name) or default)
	size = f"{get('page-width', '')} {get('page-height', '')}" if options.get("page-width") and options.get("page-height") else get("page-size", "A4")
	if get("orientation", "").lower() == "landscape":
		size += " landscape"
	repeated = f'class="{REPEATED}"' in html
	# With a letterhead the top margin only made room for it.
	top = "10mm" if repeated and "<thead>" in html else get("margin-top", "15mm")
	bottom = "15mm" if repeated and "<tfoot>" in html else get("margin-bottom", "15mm")
	return f"<style>@page {{ size: {size}; margin: {top} {get('margin-right', '15mm')} {bottom} {get('margin-left', '15mm')}; }} .print-format {{ margin: 0 !important; padding: 0 !important; max-width: none !important; }}</style>"


def from_string(html, output_path=None, options=None, **kwargs):
	"""Stands in for wkhtmltopdf, which version 15 uses."""
	with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
		page, pdf = Path(folder) / "page.html", Path(folder) / "page.pdf"
		page.write_text(html.replace("</head>", page_rule(options or {}, html) + "</head>", 1), encoding="utf-8")
		subprocess.run([edge(), "--headless=new", "--disable-gpu", "--no-first-run", "--no-pdf-header-footer",
			f"--user-data-dir={folder}/profile", f"--print-to-pdf={pdf}", page.as_uri()],
			timeout=60, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
		if not pdf.exists():
			raise OSError("Edge could not create the PDF")
		data = pdf.read_bytes()
	if output_path:
		Path(output_path).write_bytes(data)
		return True
	return data
