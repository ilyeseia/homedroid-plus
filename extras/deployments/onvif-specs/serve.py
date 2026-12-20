"""Static viewer for onvif/specs, as the repo's doc/index.html suggests ("serve the files using a local web server").

The spec documents (doc/*.xml) carry <?xml-stylesheet href="docbook.xsl"?> and rely on the browser's XSLT,
which current browsers are dropping, so they are rendered here with lxml instead (cached per file mtime).
WSDL pages keep using the repo's own SaxonJS viewer (plain JavaScript, works everywhere).
"""
import mimetypes
import os
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from lxml import etree

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site")
DOC = os.path.join(ROOT, "doc")
for ext in (".wsdl", ".xsd", ".xsl", ".xml"):
    mimetypes.add_type("text/xml", ext)  # a download otherwise, see doc/index.html
mimetypes.add_type("application/json", ".json")

_parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
_access = etree.XSLTAccessControl(read_network=False, write_file=False, create_dir=False, write_network=False)
_cache, _lock = {}, threading.Lock()


def render(path):
    """HTML for a spec document, or None if it is not one (no docbook.xsl stylesheet)."""
    key = (path, os.stat(path).st_mtime_ns, os.stat(os.path.join(DOC, "docbook.xsl")).st_mtime_ns)
    with _lock:
        if key in _cache:
            return _cache[key]
    tree = etree.parse(path, _parser)
    pis = [p for p in tree.xpath("/processing-instruction('xml-stylesheet')") if "docbook.xsl" in p.text]
    html = None
    if pis:
        xslt = etree.XSLT(etree.parse(os.path.join(DOC, "docbook.xsl"), _parser), access_control=_access)
        html = str(xslt(tree)).encode("utf-8")
    with _lock:
        _cache.clear() if len(_cache) > 40 else None
        _cache[key] = html
    return html


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path in ("", "/"):
            self.send_response(302)
            self.send_header("Location", "/doc/index.html")
            self.end_headers()
            return
        local = os.path.realpath(os.path.join(ROOT, unquote(url.path).lstrip("/")))
        if (url.query != "raw" and local.endswith(".xml") and os.path.dirname(local) == DOC
                and os.path.isfile(local)):
            try:
                html = render(local)
            except (etree.XMLSyntaxError, etree.XSLTError) as e:
                self.send_error(500, "render failed: %s" % e)
                return
            if html is not None:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
        super().do_GET()  # translate_path keeps requests inside ROOT


def main():
    if sys.argv[1:] == ["selftest"]:
        names = sorted(n for n in os.listdir(DOC) if n.endswith(".xml"))
        def ok(n):  # rendered page shows the document's own title
            title = etree.parse(os.path.join(DOC, n), _parser).findtext(".//{http://docbook.org/ns/docbook}title")
            return bool(title) and title.strip().encode("utf-8") in (render(os.path.join(DOC, n)) or b"")
        bad = [n for n in names if not ok(n)]
        print("rendered", len(names) - len(bad), "of", len(names), "bad:", bad)
        sys.exit(1 if bad else 0)
    # warm the cache: the first render of a big spec takes seconds on the box's ARM cores
    threading.Thread(target=lambda: [render(os.path.join(DOC, n)) for n in sorted(os.listdir(DOC))
                                     if n.endswith(".xml")], daemon=True).start()
    port = int(os.environ.get("PORT", "8890"))
    srv = ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=ROOT))
    print("onvif-specs on 127.0.0.1:%d" % port, flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
